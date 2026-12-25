
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError

from fleet.models import Driver, Trailer, Vehicle
from operations.models import OperationHistory, TransportOperation
from operations.services import assign_resources, find_resource_conflicts
from operations.tests import OperationTestBase


class AssignResourcesTests(OperationTestBase):

    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            email="DEMO-AZIZ-op-assign@example.test",
            username="demo-aziz-dispatcher",
            password="not-a-real-password",
        )
        self.other_vehicle = Vehicle.objects.create(
            registration_number="DEMO-AZIZ-OPS-TRUCK-02",
            vehicle_type="Test",
        )
        self.other_driver = Driver.objects.create(
            full_name="DEMO-AZIZ-DRIVER-02",
        )
        self.other_trailer = Trailer.objects.create(
            registration_number="DEMO-AZIZ-OPS-TRAILER-02",
        )

    def planned(self, **overrides):
        operation = self.build(**overrides)
        operation.save()
        return operation

    def assign(self, operation, **overrides):
        values = {
            "vehicle": self.vehicle,
            "driver": self.driver,
            "planned_end_at": self.end,
        }
        values.update(overrides)
        return assign_resources(operation.pk, **values)

    def reserve(self, status=TransportOperation.Status.ASSIGNED, **overrides):
        """Save an operation that already reserves resources."""
        values = {
            "vehicle": self.vehicle,
            "driver": self.driver,
            "status": status,
            "planned_end_at": self.end,
        }
        if status == TransportOperation.Status.IN_PROGRESS:
            values["actual_started_at"] = self.start
        values.update(overrides)
        operation = self.build(**values)
        operation.save()
        return operation

    # ---- success -------------------------------------------------

    def test_assign_sets_resources_status_and_history(self):
        operation = self.planned()

        result = assign_resources(
            operation.pk,
            vehicle=self.vehicle,
            driver=self.driver,
            trailer=self.trailer,
            planned_end_at=self.end,
            changed_by=self.user,
            notes="Affectation test",
        )

        operation.refresh_from_db()
        self.assertEqual(result.pk, operation.pk)
        self.assertEqual(operation.status, TransportOperation.Status.ASSIGNED)
        self.assertEqual(operation.vehicle, self.vehicle)
        self.assertEqual(operation.driver, self.driver)
        self.assertEqual(operation.trailer, self.trailer)
        self.assertEqual(operation.planned_end_at, self.end)

        entry = OperationHistory.objects.get(operation=operation)
        self.assertEqual(
            entry.previous_status, TransportOperation.Status.PLANNED
        )
        self.assertEqual(
            entry.new_status, TransportOperation.Status.ASSIGNED
        )
        self.assertEqual(entry.changed_by, self.user)

    def test_trailer_is_optional(self):
        operation = self.planned()
        self.assign(operation)
        operation.refresh_from_db()
        self.assertIsNone(operation.trailer)

    # ---- invalid input ---------------------------------------------

    def test_only_planned_operations_can_be_assigned(self):
        operation = self.planned()
        self.assign(operation)

        with self.assertRaises(ValidationError):
            self.assign(
                operation,
                vehicle=self.other_vehicle,
                driver=self.other_driver,
            )

    def test_planned_end_must_be_after_planned_start(self):
        operation = self.planned()

        for end in (self.start, self.start - timedelta(hours=1)):
            with self.subTest(end=end):
                with self.assertRaises(ValidationError):
                    self.assign(operation, planned_end_at=end)

        operation.refresh_from_db()
        self.assertEqual(operation.status, TransportOperation.Status.PLANNED)

    # ---- conflicts -------------------------------------------------

    def assert_assignment_rejected(self, operation, **overrides):
        with self.assertRaises(ValidationError):
            self.assign(operation, **overrides)

        operation.refresh_from_db()
        self.assertEqual(operation.status, TransportOperation.Status.PLANNED)
        self.assertIsNone(operation.vehicle)
        self.assertEqual(OperationHistory.objects.count(), 0)

    def test_vehicle_conflict_is_rejected(self):
        self.reserve()
        operation = self.planned()
        self.assert_assignment_rejected(
            operation, driver=self.other_driver
        )

    def test_driver_conflict_is_rejected(self):
        self.reserve()
        operation = self.planned()
        self.assert_assignment_rejected(
            operation, vehicle=self.other_vehicle
        )

    def test_trailer_conflict_is_rejected(self):
        self.reserve(trailer=self.trailer)
        operation = self.planned()
        self.assert_assignment_rejected(
            operation,
            vehicle=self.other_vehicle,
            driver=self.other_driver,
            trailer=self.trailer,
        )

    def test_in_progress_operation_reserves_resources(self):
        self.reserve(status=TransportOperation.Status.IN_PROGRESS)
        operation = self.planned()
        self.assert_assignment_rejected(operation)

    def test_partial_overlap_is_a_conflict(self):
        self.reserve()
        operation = self.planned(
            planned_start_at=self.start + timedelta(hours=3),
        )
        self.assert_assignment_rejected(
            operation,
            planned_end_at=self.end + timedelta(hours=2),
        )

    def test_back_to_back_operations_are_allowed(self):
        self.reserve()
        operation = self.planned(planned_start_at=self.end)
        self.assign(
            operation,
            planned_end_at=self.end + timedelta(hours=2),
        )
        operation.refresh_from_db()
        self.assertEqual(operation.status, TransportOperation.Status.ASSIGNED)

    def test_other_resources_are_not_in_conflict(self):
        self.reserve()
        operation = self.planned()
        self.assign(
            operation,
            vehicle=self.other_vehicle,
            driver=self.other_driver,
        )
        operation.refresh_from_db()
        self.assertEqual(operation.status, TransportOperation.Status.ASSIGNED)

    def test_completed_and_cancelled_operations_release_resources(self):
        self.reserve(
            status=TransportOperation.Status.COMPLETED,
            actual_started_at=self.start,
            actual_ended_at=self.end,
        )
        self.reserve(status=TransportOperation.Status.CANCELLED)

        operation = self.planned()
        self.assign(operation)
        operation.refresh_from_db()
        self.assertEqual(operation.status, TransportOperation.Status.ASSIGNED)

    def test_legacy_operation_without_planned_end_is_ignored(self):
        legacy = self.build(
            status=TransportOperation.Status.ASSIGNED,
            vehicle=self.vehicle,
            driver=self.driver,
        )
        legacy.save()

        operation = self.planned()
        self.assign(operation)
        operation.refresh_from_db()
        self.assertEqual(operation.status, TransportOperation.Status.ASSIGNED)

    # ---- find_resource_conflicts -------------------------------------

    def test_find_conflicts_excludes_the_given_operation(self):
        reserved = self.reserve()

        conflicts = find_resource_conflicts(
            start=self.start,
            end=self.end,
            vehicle=self.vehicle,
        )
        self.assertEqual(list(conflicts), [reserved])

        conflicts = find_resource_conflicts(
            start=self.start,
            end=self.end,
            vehicle=self.vehicle,
            exclude_operation_id=reserved.pk,
        )
        self.assertEqual(conflicts.count(), 0)

    def test_find_conflicts_without_resources_returns_nothing(self):
        self.reserve()
        conflicts = find_resource_conflicts(start=self.start, end=self.end)
        self.assertEqual(conflicts.count(), 0)