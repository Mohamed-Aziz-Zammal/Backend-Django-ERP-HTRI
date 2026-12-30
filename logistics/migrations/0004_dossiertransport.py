from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("logistics", "0003_container_status_container_status_updated_at_and_more")]

    operations = [
        migrations.CreateModel(
            name="DossierTransport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("flow", models.CharField(choices=[("EXPORT", "Export"), ("IMPORT", "Import")], max_length=6)),
                ("total_price", models.DecimalField(decimal_places=3, max_digits=15)),
                ("contact_phone", models.CharField(max_length=30)),
                ("customer_location", models.CharField(max_length=255)),
                ("vessel_at", models.DateTimeField()),
                ("vessel_name", models.CharField(blank=True, max_length=100)),
                ("expected_quantity", models.PositiveIntegerField()),
                ("container_type", models.CharField(blank=True, max_length=30)),
                ("shipping_line", models.CharField(blank=True, max_length=100)),
                ("empty_return_location", models.CharField(blank=True, max_length=255)),
                ("dossier", models.OneToOneField(on_delete=models.CASCADE, related_name="transport", to="logistics.dossier")),
            ],
        ),
    ]
