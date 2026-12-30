from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("operations", "0007_operationhistory_container_status"),
        ("logistics", "0004_dossiertransport"),
    ]

    operations = [
        migrations.AddField(
            model_name="transportoperation", name="customer_requested_at",
            field=models.DateTimeField(null=True, blank=True, editable=False,
                                       verbose_name="Rendez-vous client export"),
        ),
        migrations.AddConstraint(
            model_name="transportoperation",
            constraint=models.UniqueConstraint(
                fields=["booking_container"], condition=models.Q(customer_requested_at__isnull=False),
                name="unique_export_appointment_per_link",
            ),
        ),
    ]
