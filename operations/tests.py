
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from customers.models import Customer
from fleet.models import Driver, Trailer, Vehicle
from logistics.models import (
    Booking,
    BookingContainer,
    Container,
    Dossier,
)
from operations.models import OperationHistory, TransportOperation


class OperationTestBase(TestCase):

    def setUp(self):
        customer = Customer.objects.create(name="DEMO-AZIZ-CUSTOMER")
        dossier = Dossier.objects.create(
            dossier_reference="DEMO-AZIZ-DOS-001",
            customer=customer,
        )
        booking = Booking.objects.create(
            dossier=dossier,
            booking_reference="DEMO-AZIZ-BKG-001",
        )

        self.container = Container.objects.create(
            container_number="DEMO-AZIZ-CONT-001",
        )
        self.other_container = Container.objects.create(
            container_number="DEMO-AZIZ-CONT-002",
        )
        self.booking_container = BookingContainer.objects.create(
            booking=booking,
            container=self.container,
        )

        self.vehicle = Vehicle.objects.create(
            registration_number="DEMO-AZIZ-OPS-TRUCK-01",
            vehicle_type="Test",
        )
        self.driver = Driver.objects.create(
            full_name="DEMO-AZIZ-DRIVER-01",
        )
        self.trailer = Trailer.objects.create(
            registration_number="DEMO-AZIZ-OPS-TRAILER-01",
        )

        self.start = timezone.now().replace(microsecond=0)
        self.end = self.start + timedelta(hours=4)
        self._bt_counter = 0

    def build(self, **overrides):
        """Return an unsaved operation that is valid as PLANNED."""
        self._bt_counter += 1
        values = {
            "bt_number": f"DEMO-AZIZ-BT-{self._bt_counter:03d}",
            "booking_container": self.booking_container,
            "container": self.container,
            "flow": TransportOperation.Flow.EXPORT,
            "status": TransportOperation.Status.PLANNED,
            "planned_start_at": self.start,
            "departure": "DEMO-AZIZ-A",
            "destination": "DEMO-AZIZ-B",
        }
        values.update(overrides)
        return TransportOperation(**values)

    def build_assigned(self, **overrides):
        values = {
            "status": TransportOperation.Status.ASSIGNED,
            "vehicle": self.vehicle,
            "driver": self.driver,
            "planned_end_at": self.end,
        }
        values.update(overrides)
        return self.build(**values)

    def error_fields(self, operation):
        with self.assertRaises(ValidationError) as context:
            operation.full_clean()
        return context.exception.message_dict


class OperationPlanningRulesTests(OperationTestBase):

    def test_planned_operation_without_resources_is_valid(self):
        self.build().full_clean()

    def test_planned_operation_rejects_assigned_resources(self):
        for field, value in (
            ("vehicle", self.vehicle),
            ("driver", self.driver),
            ("trailer", self.trailer),
        ):
            with self.subTest(field=field):
                errors = self.error_fields(self.build(**{field: value}))
                self.assertIn("status", errors)

    def test_flow_is_required_on_new_operations(self):
        errors = self.error_fields(self.build(flow=None))
        self.assertIn("flow", errors)

    def test_booking_container_is_required_on_new_operations(self):
        errors = self.error_fields(self.build(booking_container=None))
        self.assertIn("booking_container", errors)

    def test_booking_container_must_match_container(self):
        errors = self.error_fields(
            self.build(container=self.other_container)
        )
        self.assertIn("booking_container", errors)

    def test_bt_number_must_be_unique(self):
        first = self.build()
        first.full_clean()
        first.save()

        duplicate = self.build(bt_number=first.bt_number)
        self.assertIn("bt_number", self.error_fields(duplicate))

    def test_planned_end_must_be_after_planned_start(self):
        for end in (self.start, self.start - timedelta(hours=1)):
            with self.subTest(end=end):
                errors = self.error_fields(self.build(planned_end_at=end))
                self.assertIn("planned_end_at", errors)


class OperationAssignmentRulesTests(OperationTestBase):

    def test_assigned_requires_vehicle_driver_and_planned_end(self):
        operation = self.build(
            status=TransportOperation.Status.ASSIGNED,
        )
        errors = self.error_fields(operation)

        self.assertIn("vehicle", errors)
        self.assertIn("driver", errors)
        self.assertIn("planned_end_at", errors)

    def test_assigned_operation_without_trailer_is_valid(self):
        self.build_assigned().full_clean()

    def test_assigned_operation_with_trailer_is_valid(self):
        self.build_assigned(trailer=self.trailer).full_clean()

    def test_in_progress_requires_actual_start(self):
        operation = self.build_assigned(
            status=TransportOperation.Status.IN_PROGRESS,
        )
        self.assertIn("actual_started_at", self.error_fields(operation))

        operation.actual_started_at = self.start
        operation.full_clean()

    def test_completed_requires_actual_start_and_end(self):
        operation = self.build_assigned(
            status=TransportOperation.Status.COMPLETED,
        )
        errors = self.error_fields(operation)
        self.assertIn("actual_started_at", errors)
        self.assertIn("actual_ended_at", errors)

        operation.actual_started_at = self.start
        operation.actual_ended_at = self.end
        operation.full_clean()

    def test_actual_end_cannot_precede_actual_start(self):
        operation = self.build_assigned(
            status=TransportOperation.Status.COMPLETED,
            actual_started_at=self.end,
            actual_ended_at=self.start,
        )
        self.assertIn("actual_ended_at", self.error_fields(operation))

    def test_cancelled_operation_does_not_require_resources(self):
        self.build(status=TransportOperation.Status.CANCELLED).full_clean()


class OperationDatabaseConstraintTests(OperationTestBase):
    """
    save() does not call full_clean(), so these tests prove
    that the database itself rejects invalid dates.
    """

    def create_directly(self, **overrides):
        operation = self.build(**overrides)
        with self.assertRaises(IntegrityError), transaction.atomic():
            operation.save()

    def test_database_rejects_planned_end_not_after_start(self):
        self.create_directly(planned_end_at=self.start)

    def test_database_rejects_actual_end_without_actual_start(self):
        self.create_directly(actual_ended_at=self.end)

    def test_database_rejects_actual_end_before_actual_start(self):
        self.create_directly(
            actual_started_at=self.end,
            actual_ended_at=self.start,
        )

    def test_database_accepts_valid_dates(self):
        operation = self.build_assigned(
            actual_started_at=self.start,
            actual_ended_at=self.end,
        )
        operation.save()
        self.assertIsNotNone(operation.pk)


class OperationHistoryTests(OperationTestBase):

    def test_history_records_status_change(self):
        operation = self.build()
        operation.save()

        entry = OperationHistory.objects.create(
            operation=operation,
            previous_status=None,
            new_status=TransportOperation.Status.PLANNED,
        )

        self.assertEqual(operation.history.count(), 1)
        self.assertIn("Planifiée", str(entry))

    def test_operation_with_history_cannot_be_deleted(self):
        operation = self.build()
        operation.save()
        OperationHistory.objects.create(
            operation=operation,
            new_status=TransportOperation.Status.PLANNED,
        )

        from django.db.models import ProtectedError

        with self.assertRaises(ProtectedError):
            operation.delete()