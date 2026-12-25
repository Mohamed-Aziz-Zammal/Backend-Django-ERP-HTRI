from datetime import datetime, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.utils import timezone as django_timezone

from logistics.models import BookingContainer, ContainerMovement
from operations.models import OperationHistory, TransportOperation
from operations.services import _operation_bt_number, create_operation
from operations.tests import OperationTestBase


class CreateOperationTests(OperationTestBase):
    def setUp(self):
        super().setUp()
        self.user = get_user_model().objects.create_user(
            username="DEMO-AZIZ-planner",
            email="DEMO-AZIZ-op-plan@example.test",
        )
        self.inputs = {
            "booking_container": self.booking_container,
            "flow": TransportOperation.Flow.EXPORT,
            "operation_type": TransportOperation.OperationType.DELIVERY,
            "planned_start_at": self.start,
            "changed_by": self.user,
        }

    def assert_rolled_back(self):
        self.assertFalse(TransportOperation.objects.exists())
        self.assertFalse(OperationHistory.objects.exists())
        self.assertFalse(ContainerMovement.objects.exists())

    def test_planned_state_and_history(self):
        original = (self.container.status, self.container.status_updated_at)
        operation = create_operation(**self.inputs)
        operation.refresh_from_db()
        year = django_timezone.localtime(operation.created_at).year
        self.assertEqual(operation.bt_number, f"BT-{year}-{operation.pk:06d}")
        self.assertEqual(operation.status, TransportOperation.Status.PLANNED)
        self.assertEqual(operation.booking_container, self.booking_container)
        self.assertEqual(operation.container, self.container)
        self.assertEqual(operation.planned_start_at, self.start)
        self.assertEqual((operation.departure, operation.destination, operation.rotations), ("", "", 1))
        for field in ("driver", "vehicle", "trailer", "planned_end_at", "actual_started_at", "actual_ended_at"):
            self.assertIsNone(getattr(operation, field))
        history = OperationHistory.objects.get()
        self.assertEqual(history.operation, operation)
        self.assertIsNone(history.previous_status)
        self.assertEqual(history.new_status, TransportOperation.Status.PLANNED)
        self.assertEqual(history.changed_by, self.user)
        self.assertIsNone(history.container_status_before)
        self.assertIsNone(history.container_status_after)
        self.assertEqual(history.notes, "")
        self.container.refresh_from_db()
        self.assertEqual((self.container.status, self.container.status_updated_at), original)
        self.assertFalse(ContainerMovement.objects.exists())

    def test_tunis_creation_year_even_with_different_active_timezone(self):
        instant = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)
        self.inputs["planned_start_at"] = datetime(2028, 1, 1, tzinfo=timezone.utc)
        with django_timezone.override("UTC"), patch("django.utils.timezone.now", return_value=instant):
            operation = create_operation(**self.inputs)
        operation.refresh_from_db()
        self.assertEqual(operation.created_at, instant)
        self.assertEqual(operation.bt_number, f"BT-2027-{operation.pk:06d}")

    def test_bt_padding_and_long_ids(self):
        operation = self.build(created_at=datetime(2026, 6, 1, tzinfo=timezone.utc))
        for pk, suffix in ((42, "000042"), (1234567, "1234567")):
            operation.pk = pk
            self.assertEqual(_operation_bt_number(operation), f"BT-2026-{suffix}")

    def test_invalid_direct_inputs(self):
        for field, values in {
            "booking_container": [None, 1],
            "rotations": [0, -1, None, True, 1.5, "2"],
            "planned_start_at": [None, []],
            "flow": [None, "invalid"],
            "operation_type": [None, "invalid"],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaises(ValidationError) as error:
                        create_operation(**{**self.inputs, field: value})
                    self.assertIn(field, error.exception.message_dict)
                    self.assert_rolled_back()
        del self.inputs["booking_container"]
        with self.assertRaises(ValidationError) as error:
            create_operation(**self.inputs)
        self.assertIn("booking_container", error.exception.message_dict)
        self.assert_rolled_back()

    def test_bt_generation_failure_rolls_back(self):
        with patch("operations.services._operation_bt_number", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                create_operation(**self.inputs)
        self.assert_rolled_back()

    def test_final_validation_failure_rolls_back(self):
        with patch("operations.services._operation_bt_number", return_value="X" * 51):
            with self.assertRaises(ValidationError) as error:
                create_operation(**self.inputs)
        self.assertIn("bt_number", error.exception.message_dict)
        self.assert_rolled_back()

    def test_history_failure_rolls_back(self):
        with patch.object(OperationHistory.objects, "create", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                create_operation(**self.inputs)
        self.assert_rolled_back()

    def test_existing_bt_is_caught_by_full_clean(self):
        existing = self.build(bt_number="BT-2026-000042")
        existing.save()
        before = TransportOperation.objects.values().get()
        with patch("operations.services._operation_bt_number", return_value=existing.bt_number):
            with self.assertRaises(ValidationError) as error:
                create_operation(**self.inputs)
        self.assertEqual(error.exception.error_dict["bt_number"][0].code, "unique")
        self.assertEqual(TransportOperation.objects.values().get(), before)
        self.assertFalse(OperationHistory.objects.exists())

    def test_database_collision_after_final_validation(self):
        original_save = TransportOperation.save

        def insert_competitor(operation, *args, **kwargs):
            if operation.pk is not None:
                original_save(self.build(bt_number=operation.bt_number))
            return original_save(operation, *args, **kwargs)

        with patch.object(TransportOperation, "save", insert_competitor):
            with self.assertRaises(ValidationError) as error:
                create_operation(**self.inputs)
        self.assertEqual(error.exception.message_dict, {"bt_number": ["Ce numéro de BT existe déjà."]})
        self.assertIsInstance(error.exception.__cause__, IntegrityError)
        self.assertEqual(error.exception.__cause__.__cause__.sqlstate, "23505")
        self.assert_rolled_back()

    def test_unrelated_integrity_error_propagates(self):
        def duplicate_pk(operation, **kwargs):
            self.build(pk=operation.pk).save(force_insert=True)

        with patch.object(OperationHistory.objects, "create", side_effect=duplicate_pk):
            with self.assertRaises(IntegrityError) as error:
                create_operation(**self.inputs)
        self.assertEqual(error.exception.__cause__.sqlstate, "23505")
        self.assertEqual(error.exception.__cause__.diag.constraint_name, "operations_transport_operation_pkey")
        self.assert_rolled_back()

    def assert_containers_unchanged(self):
        for container in (self.container, self.other_container):
            before = container.status, container.status_updated_at
            container.refresh_from_db()
            self.assertEqual((container.status, container.status_updated_at), before)
        self.assertFalse(ContainerMovement.objects.exists())

    def test_create_reloads_changed_booking_container(self):
        stale = BookingContainer.objects.select_related("container", "booking").get(
            pk=self.booking_container.pk
        )
        BookingContainer.objects.filter(pk=stale.pk).update(container=self.other_container)
        self.assertEqual(stale.container, self.container)

        operation = create_operation(**{**self.inputs, "booking_container": stale})
        operation.refresh_from_db()
        self.assertEqual(operation.container_id, self.other_container.pk)
        self.assertEqual(operation.booking_container_id, stale.pk)
        self.assertEqual(operation.booking_container.container_id, operation.container_id)
        self.assertEqual(operation.status, TransportOperation.Status.PLANNED)
        history = OperationHistory.objects.get()
        self.assertEqual(history.operation, operation)
        self.assertEqual(history.new_status, operation.status)
        self.assertEqual(history.changed_by, self.user)
        self.assert_containers_unchanged()

    def test_create_rejects_deleted_booking_container(self):
        stale = BookingContainer.objects.select_related("container", "booking").get(
            pk=self.booking_container.pk
        )
        BookingContainer.objects.filter(pk=stale.pk).delete()

        with self.assertRaises(ValidationError) as error:
            create_operation(**{**self.inputs, "booking_container": stale})
        self.assertEqual(error.exception.message_dict, {
            "booking_container": ["Le conteneur de réservation sélectionné n'existe plus."]
        })
        self.assertFalse(BookingContainer.objects.filter(pk=stale.pk).exists())
        self.assert_rolled_back()
        self.assert_containers_unchanged()

    def test_reloaded_booking_container_rolls_back_on_history_failure(self):
        stale = BookingContainer.objects.select_related("container", "booking").get(
            pk=self.booking_container.pk
        )
        BookingContainer.objects.filter(pk=stale.pk).update(container=self.other_container)

        def fail_history(operation, **kwargs):
            self.assertEqual(operation.container_id, self.other_container.pk)
            raise RuntimeError("DEMO-AZIZ-history")

        with patch.object(OperationHistory.objects, "create", side_effect=fail_history):
            with self.assertRaisesRegex(RuntimeError, "DEMO-AZIZ-history"):
                create_operation(**{**self.inputs, "booking_container": stale})
        current = BookingContainer.objects.get(pk=stale.pk)
        self.assertEqual(current.container_id, self.other_container.pk)
        self.assert_rolled_back()
        self.assert_containers_unchanged()
