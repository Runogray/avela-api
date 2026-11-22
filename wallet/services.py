"""Wallet services: top-ups paid on Paystack."""
from django.utils import timezone

from config.constants import naira
from integrations.gateways import LOCAL_CHANNELS, payment_gateway
from .models import TopUp, Wallet


class TopUpUnavailable(Exception):
    """Paystack couldn't start the payment."""


def start_topup(host, amount_kobo: int, callback_url: str) -> TopUp:
    """Create a top-up and its Paystack checkout. The host pays the fee on top
    so the wallet is credited the whole amount."""
    from giving.services import card_fee_kobo
    wallet, _ = Wallet.objects.get_or_create(host=host)
    fee = card_fee_kobo(amount_kobo)
    init = payment_gateway.init_transaction(
        amount_kobo=amount_kobo + fee, email=host.email,
        metadata={"kind": "topup", "user_id": str(host.id), "fee_kobo": fee},
        callback_url=callback_url, channels=LOCAL_CHANNELS)
    if not init.get("reference") or not init.get("checkout_url"):
        raise TopUpUnavailable()
    topup = TopUp.objects.create(wallet=wallet, amount_kobo=amount_kobo, fee_kobo=fee,
                                 gateway_reference=init["reference"])
    topup.checkout_url = init["checkout_url"]
    return topup


def settle_topup(topup: TopUp) -> TopUp:
    """Ask Paystack how the payment went; credit the wallet only once it has
    succeeded for the full amount + fee. Safe to call again (webhook, or the
    host landing back on the top-up page)."""
    if topup.status != TopUp.Status.INITIATED:
        return topup
    tx = payment_gateway.fetch(topup.gateway_reference)
    status = tx.get("status")
    paid = tx.get("amount")
    if status == "success" and (paid is None or paid >= topup.amount_kobo + topup.fee_kobo):
        return confirm_topup(topup)
    if status in ("failed", "abandoned", "reversed"):
        topup.status = TopUp.Status.FAILED
        topup.save(update_fields=["status"])
    return topup


def confirm_topup(topup: TopUp) -> TopUp:
    """Mark a top-up paid and credit the host's available balance (idempotent)."""
    if topup.status == TopUp.Status.PAID:
        return topup
    topup.status = TopUp.Status.PAID
    topup.paid_at = timezone.now()
    topup.save(update_fields=["status", "paid_at"])
    topup.wallet.credit_available(topup.amount_kobo, memo="Wallet top-up")

    from accounts.services import notify
    notify(topup.wallet.host, "wallet", "Wallet funded",
           f"{naira(topup.amount_kobo)} was added to your wallet.", link="/wallet")
    return topup
