from unittest import mock

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import User
from wallet.models import TopUp, Wallet


@override_settings(PAYSTACK_SECRET_KEY="sk_test_avela", PAYSTACK_WEBHOOK_SECRET="")
class TopUpTests(TestCase):
    """Hosts top up their wallet on Paystack, paying the fee on top."""

    def setUp(self):
        self.host = User.objects.create_user("host@avela.test", "pass-12345", first_name="Amara")
        self.client = APIClient()
        self.client.force_authenticate(self.host)

    def start(self, naira=10_000, **extra):
        return self.client.post("/api/wallet/top-up/", {"amount_kobo": naira * 100, **extra},
                                format="json")

    def test_fee_quote(self):
        res = self.client.get("/api/wallet/top-up-fee/?amount_kobo=1000000")
        self.assertEqual(res.data, {"amount_kobo": 1_000_000, "fee_kobo": 25_400, "total_kobo": 1_025_400})

    def test_top_up_goes_to_paystack_and_back(self):
        res = self.start(10_000, return_origin="http://localhost:3000")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data["fee_kobo"], 25_400)
        self.assertTrue(res.data["checkout_url"].startswith("http://localhost:3000/wallet/top-up?reference="))
        ref = res.data["reference"]
        # Untrusted return sites fall back to the live one.
        other = self.start(10_000, return_origin="https://evil.example")
        self.assertTrue(other.data["checkout_url"].startswith("https://avelaevent.com/wallet/top-up"))

        # Landing back on the page settles it: the wallet gets the whole ₦10,000.
        status = self.client.get(f"/api/wallet/top-up/{ref}/")
        self.assertEqual(status.data["status"], "paid")
        self.assertEqual(status.data["balance_kobo"], 1_000_000)
        # Again (or the webhook too) doesn't credit twice.
        self.client.get(f"/api/wallet/top-up/{ref}/")
        self.client.post("/api/webhooks/payment/", {"event": "charge.success", "data": {"reference": ref}},
                         format="json")
        self.assertEqual(Wallet.objects.get(host=self.host).available_kobo, 1_000_000)

    def test_short_or_failed_payments_never_credit(self):
        ref = self.start(10_000).data["reference"]
        with mock.patch("wallet.services.payment_gateway.fetch",
                        return_value={"status": "success", "amount": 1_000_000}):  # fee missing
            self.assertEqual(self.client.get(f"/api/wallet/top-up/{ref}/").data["status"], "initiated")
        with mock.patch("wallet.services.payment_gateway.fetch", return_value={"status": "abandoned"}):
            self.assertEqual(self.client.get(f"/api/wallet/top-up/{ref}/").data["status"], "failed")
        self.assertEqual(Wallet.objects.get(host=self.host).available_kobo, 0)

    def test_only_your_own_top_ups(self):
        ref = self.start().data["reference"]
        other = User.objects.create_user("other@avela.test", "pass-12345")
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(f"/api/wallet/top-up/{ref}/").status_code, 404)

    def test_limits(self):
        self.assertEqual(self.start(100).status_code, 400)
        self.assertEqual(self.start(3_000_000).status_code, 400)
        self.assertFalse(TopUp.objects.exists())

    @override_settings(PAYSTACK_SECRET_KEY="", DEBUG=False)
    def test_off_without_paystack(self):
        self.assertEqual(self.start().status_code, 409)
