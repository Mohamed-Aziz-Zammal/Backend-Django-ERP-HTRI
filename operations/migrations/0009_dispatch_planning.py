from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("operations", "0008_export_appointment"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="DispatchLoad",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("priority", models.PositiveIntegerField()),
                ("route", models.CharField(max_length=6, choices=[("DIRECT", "Direct"), ("PARK", "Via parc HTRI")])),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ["priority", "pk"],
                "constraints": [models.CheckConstraint(condition=models.Q(priority__gt=0), name="positive_dispatch_priority")],
            },
        ),
        migrations.CreateModel(
            name="DispatchItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("approved_at", models.DateTimeField(blank=True, null=True)),
                ("approved_by", models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, to=settings.AUTH_USER_MODEL)),
                ("booking_container", models.OneToOneField(on_delete=models.PROTECT, related_name="dispatch_item", to="logistics.bookingcontainer")),
                ("load", models.ForeignKey(on_delete=models.CASCADE, related_name="items", to="operations.dispatchload")),
                ("operation", models.OneToOneField(blank=True, null=True, on_delete=models.PROTECT, related_name="dispatch_item", to="operations.transportoperation")),
            ],
        ),
    ]
