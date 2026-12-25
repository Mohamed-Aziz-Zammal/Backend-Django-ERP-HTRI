
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone

from fleet.models import Driver, Vehicle
from operations.models import OperationHistory, TransportOperation
from operations.services import (
    assign_resources,
    cancel_operation,
    complete_operation,
    start_operation,
)
from operations.tests import OperationTestBase

Status = TransportOperation.Status


class OperationLifecycleTests(OperationTestBase):

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            email="DEMO-AZIZ-op-life@example.test",
            username="demo-aziz-lifecycle",
            password="not-a-real-password",
        )

    def planned(self, **overrides):
        operation = self.build(**overrides)
        operation.save()
        return operation

    def assigned(self, **overrides):
        operation = self.planned(**overrides)
        return assign_resources(
            operation.pk,
            vehicle=self.vehicle,
            driver=self.driver,
            planned_end_at=self.end,
        )

    def in_progress(self):
        operation = self.assigned()
        return start_operation(operation.pk, started_at=self.start)

    def assert_status(self, operation, status):
        operation.refresh_from_db()
        self.assertEqual(operation.status, status)

    # ---- start -----------------------------------------------------

    def test_start_sets_in_progress_actual_start_and_history(self):
        operation = self.assigned()
        OperationHistory.objects.all().delete()

        start_operation(
            operation.pk,
            started_at=self.start,
            changed_by=self.user,
            notes="Départ du dépôt",
        )

        operation.refresh_from_db()
        self.assertEqual(operation.status, Status.IN_PROGRESS)
        self.assertEqual(operation.actual_started_at, self.start)

        entry = OperationHistory.objects.get(operation=operation)
        self.assertEqual(entry.previous_status, Status.ASSIGNED)
        self.assertEqual(entry.new_status, Status.IN_PROGRESS)
        self.assertEqual(entry.changed_by, self.user)
        self.assertEqual(entry.notes, "Départ du dépôt")

    def test_start_defaults_to_now(self):
        operation = self.assigned()
        before = timezone.now()
        start_operation(operation.pk)
        after = timezone.now()

        operation.refresh_from_db()
        self.assertTrue(before <= operation.actual_started_at <= after)

    def test_start_requires_assigned_status(self):
        for operation in (self.planned(), self.in_progress()):
            with self.subTest(status=operation.status):
                with self.assertRaises(ValidationError):
                    start_operation(operation.pk)

    # ---- complete --------------------------------------------------

    def test_complete_sets_completed_actual_end_and_history(self):
        operation = self.in_progress()

        complete_operation(
            operation.pk,
            ended_at=self.end,
            changed_by=self.user,
        )

        operation.refresh_from_db()
        self.assertEqual(operation.status, Status.COMPLETED)
        self.assertEqual(operation.actual_ended_at, self.end)

        entry = OperationHistory.objects.filter(operation=operation).first()
        self.assertEqual(entry.previous_status, Status.IN_PROGRESS)
        self.assertEqual(entry.new_status, Status.COMPLETED)
        self.assertEqual(entry.changed_by, self.user)

    def test_complete_requires_in_progress_status(self):
        for operation in (self.planned(), self.assigned()):
            with self.subTest(status=operation.status):
                with self.assertRaises(ValidationError):
                    complete_operation(operation.pk)

    def test_complete_cannot_end_before_actual_start(self):
        operation = self.in_progress()
        history_count = OperationHistory.objects.count()

        with self.assertRaises(ValidationError):
            complete_operation(
                operation.pk,
                ended_at=self.start - timedelta(hours=1),
            )

        self.assert_status(operation, Status.IN_PROGRESS)
        self.assertEqual(OperationHistory.objects.count(), history_count)

    # ---- cancel ----------------------------------------------------

    def test_cancel_planned_operation(self):
        operation = self.planned()

        cancel_operation(operation.pk, changed_by=self.user, notes="Annulé")

        self.assert_status(operation, Status.CANCELLED)
        entry = OperationHistory.objects.get(operation=operation)
        self.assertEqual(entry.previous_status, Status.PLANNED)
        self.assertEqual(entry.new_status, Status.CANCELLED)

    def test_cancel_assigned_operation_releases_resources(self):
        operation = self.assigned()
        cancel_operation(operation.pk)

        operation.refresh_from_db()
        self.assertEqual(operation.status, Status.CANCELLED)
        # The record keeps its resources for history...
        self.assertEqual(operation.vehicle, self.vehicle)

        # ...but another operation can now reserve them.
        other = self.planned()
        assign_resources(
            other.pk,
            vehicle=self.vehicle,
            driver=self.driver,
            planned_end_at=self.end,
        )
        self.assert_status(other, Status.ASSIGNED)

    def test_cancel_is_rejected_after_start(self):
        in_progress = self.in_progress()

        completed = self.in_progress_other()
        complete_operation(completed.pk, ended_at=self.end)

        cancelled = self.planned()
        cancel_operation(cancelled.pk)

        for operation in (in_progress, completed, cancelled):
            with self.subTest(status=operation.status):
                operation.refresh_from_db()
                with self.assertRaises(ValidationError):
                    cancel_operation(operation.pk)

    def in_progress_other(self):
        """An in-progress operation on other resources."""
        vehicle = Vehicle.objects.create(
            registration_number="DEMO-AZIZ-LIFE-TRUCK-02",
            vehicle_type="Test",
        )
        driver = Driver.objects.create(full_name="DEMO-AZIZ-LIFE-DRIVER-02")
        operation = self.planned()
        assign_resources(
            operation.pk,
            vehicle=vehicle,
            driver=driver,
            planned_end_at=self.end,
        )
        return start_operation(operation.pk, started_at=self.start)

    # ---- legacy and full cycle ---------------------------------------

    def test_legacy_operation_cannot_start_until_completed(self):
        legacy = self.build(
            status=Status.ASSIGNED,
            vehicle=self.vehicle,
            driver=self.driver,
            flow=None,
            booking_container=None,
        )
        legacy.save()

        with self.assertRaises(ValidationError):
            start_operation(legacy.pk)

        self.assert_status(legacy, Status.ASSIGNED)
        self.assertEqual(OperationHistory.objects.count(), 0)

    def test_full_cycle_is_recorded_in_order(self):
        operation = self.planned()
        assign_resources(
            operation.pk,
            vehicle=self.vehicle,
            driver=self.driver,
            planned_end_at=self.end,
        )
        start_operation(operation.pk, started_at=self.start)
        complete_operation(operation.pk, ended_at=self.end)

        self.assert_status(operation, Status.COMPLETED)

        steps = list(
            OperationHistory.objects
            .filter(operation=operation)
            .order_by("id")
            .values_list("previous_status", "new_status")
        )
        self.assertEqual(
            steps,
            [
                (Status.PLANNED, Status.ASSIGNED),
                (Status.ASSIGNED, Status.IN_PROGRESS),
                (Status.IN_PROGRESS, Status.COMPLETED),
            ],
        )