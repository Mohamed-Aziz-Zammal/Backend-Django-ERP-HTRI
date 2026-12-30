from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("operations", "0009_dispatch_planning"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name="dispatchitem", name="stage", field=models.CharField(blank=True, default="", max_length=24)),
        migrations.AddField(
            model_name="dispatchitem", name="route_override",
            field=models.CharField(blank=True, max_length=6, choices=[("DIRECT", "Direct"), ("PARK", "Via parc HTRI")])),
        migrations.AddField(
            model_name="dispatchitem", name="parked_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            model_name="dispatchitem", name="park_operation",
            field=models.OneToOneField(blank=True, null=True, on_delete=models.PROTECT,
                                       related_name="park_item", to="operations.transportoperation")),
        migrations.CreateModel(name="DispatchEvent", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("recorded_at", models.DateTimeField(auto_now_add=True)),
            ("description", models.CharField(max_length=255)),
            ("item", models.ForeignKey(on_delete=models.PROTECT, related_name="events", to="operations.dispatchitem")),
            ("operation", models.ForeignKey(on_delete=models.PROTECT, to="operations.transportoperation")),
            ("recorded_by", models.ForeignKey(null=True, on_delete=models.SET_NULL, to=settings.AUTH_USER_MODEL)),
        ]),
        migrations.CreateModel(name="DriverBonus", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("date", models.DateField()),
            ("reason", models.CharField(max_length=200)),
            ("amount", models.DecimalField(decimal_places=3, max_digits=12)),
            ("request_id", models.UUIDField(unique=True)),
            ("recorded_at", models.DateTimeField(auto_now_add=True)),
            ("driver", models.ForeignKey(on_delete=models.PROTECT, to="fleet.driver")),
            ("operation", models.ForeignKey(on_delete=models.PROTECT, related_name="bonuses", to="operations.transportoperation")),
            ("recorded_by", models.ForeignKey(null=True, on_delete=models.SET_NULL, to=settings.AUTH_USER_MODEL)),
        ], options={"constraints": [models.CheckConstraint(condition=models.Q(amount__gt=0), name="positive_driver_bonus")]}),
    ]
