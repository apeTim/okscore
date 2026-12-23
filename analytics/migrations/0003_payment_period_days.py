from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("analytics", "0002_analysis_instructions")]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="period_days",
            # Старые оплаты считались по модели «каждая оплата месячная»
            field=models.PositiveIntegerField(default=30),
            preserve_default=False,
        ),
    ]
