from django.db import migrations


def mark_legacy_operations_assigned(apps, schema_editor):
    """
    Operations created before the workflow existed already have a driver,
    a vehicle and a BT number, so they are ASSIGNED, not PLANNED.
    planned_end_at, flow and booking_container are left empty on purpose.
    """
    TransportOperation = apps.get_model("operations", "TransportOperation")
    TransportOperation.objects.filter(
        status="PLANNED",
        driver__isnull=False,
        vehicle__isnull=False,
    ).update(status="ASSIGNED")


class Migration(migrations.Migration):

    dependencies = [
        ("operations", "0005_operation_planning_workflow"),
    ]

    operations = [
        migrations.RunPython(
            mark_legacy_operations_assigned,
            migrations.RunPython.noop,
        ),
    ]