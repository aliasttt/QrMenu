from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("business_menu", "0040_native_signup_verification"),
    ]

    operations = [
        migrations.AddField(
            model_name="menuitem",
            name="allergens",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="EU allergen codes A\u2013N declared for this item (empty list = none)",
            ),
        ),
    ]
