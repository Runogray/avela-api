from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("wallet", "0002_alter_ledgerentry_kind_topup"),
    ]

    operations = [
        migrations.AddField(
            model_name="topup",
            name="fee_kobo",
            field=models.BigIntegerField(default=0),
        ),
    ]
