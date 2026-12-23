
from django.core.exceptions import ValidationError

from logistics.models import Container, ContainerMovement
from logistics.services import change_container_status
from operations.models import OperationHistory, TransportOperation
from operations.services import (
    assign_resources,
    cancel_operation,
    complete_operation,
    start_operation,
)
from operations.tests import OperationTestBase

Flow = TransportOperation.Flow
Type = TransportOperation.OperationType
Status = TransportOperation.Status
ContainerStatus = Container.Status


class ExportContainerFlowTests(OperationTestBase):

    def set_container_status(self, status):
        Container.objects.filter(pk=self.container.pk).update(status=status)

    def container_status(self):
        self.container.refresh_from_db()
        return self.container.status

    def assigned(self, operation_type, flow=Flow.EXPORT):
        operation = self.build(flow=flow, operation_type=operation_type)
        operation.save()
        return assign_resources(
            operation.pk,
            vehicle=self.vehicle,
            driver=self.driver,
            planned_end_at=self.end,
        )

    def last_history(self, operation):
        return OperationHistory.objects.filter(operation=operation).first()

    # ---- export: empty container goes to the customer ------------------

    def test_delivery_start_sends_container_out_for_loading(self):
        operation = self.assigned(Type.DELIVERY)

        start_operation(operation.pk, started_at=self.start)

        self.assertEqual(
            self.container_status(), ContainerStatus.OUT_FOR_LOADING
        )

        entry = self.last_history(operation)
        self.assertEqual(
            entry.container_status_before, ContainerStatus.EMPTY_IN_STORAGE
        )
        self.assertEqual(
            entry.container_status_after, ContainerStatus.OUT_FOR_LOADING
        )

        movement = ContainerMovement.objects.get(container=self.container)
        self.assertIn(operation.bt_number, movement.notes)

    def test_delivery_complete_does_not_change_the_container(self):
        operation = self.assigned(Type.DELIVERY)
        start_operation(operation.pk, started_at=self.start)

        complete_operation(operation.pk, ended_at=self.end)

        self.assertEqual(
            self.container_status(), ContainerStatus.OUT_FOR_LOADING
        )
        entry = self.last_history(operation)
        self.assertEqual(entry.new_status, Status.COMPLETED)
        self.assertIsNone(entry.container_status_before)
        self.assertIsNone(entry.container_status_after)
        self.assertEqual(ContainerMovement.objects.count(), 1)

    # ---- export: loaded container goes to the port --------------------

    def test_pickup_start_marks_container_loaded_and_complete_ships_it(self):
        self.set_container_status(ContainerStatus.OUT_FOR_LOADING)
        operation = self.assigned(Type.PICKUP)

        start_operation(operation.pk, started_at=self.start)
        self.assertEqual(self.container_status(), ContainerStatus.LOADED)

        complete_operation(operation.pk, ended_at=self.end)
        self.assertEqual(self.container_status(), ContainerStatus.SHIPPED)

        entry = self.last_history(operation)
        self.assertEqual(
            entry.container_status_before, ContainerStatus.LOADED
        )
        self.assertEqual(
            entry.container_status_after, ContainerStatus.SHIPPED
        )

    def test_full_export_cycle_in_two_operations(self):
        delivery = self.assigned(Type.DELIVERY)
        start_operation(delivery.pk, started_at=self.start)
        complete_operation(delivery.pk, ended_at=self.end)

        pickup = self.assigned(Type.PICKUP)
        start_operation(pickup.pk, started_at=self.end)
        complete_operation(pickup.pk, ended_at=self.end)

        self.assertEqual(self.container_status(), ContainerStatus.SHIPPED)

        movements = list(
            ContainerMovement.objects
            .filter(container=self.container)
            .order_by("id")
            .values_list("previous_status", "new_status")
        )
        self.assertEqual(
            movements,
            [
                (ContainerStatus.EMPTY_IN_STORAGE,
                 ContainerStatus.OUT_FOR_LOADING),
                (ContainerStatus.OUT_FOR_LOADING, ContainerStatus.LOADED),
                (ContainerStatus.LOADED, ContainerStatus.SHIPPED),
            ],
        )

    # ---- wrong container status blocks the operation -------------------

    def test_start_is_rejected_when_container_has_wrong_status(self):
        # A pickup needs OUT_FOR_LOADING, but the container is still empty.
        operation = self.assigned(Type.PICKUP)
        history_count = OperationHistory.objects.count()

        with self.assertRaises(ValidationError):
            start_operation(operation.pk, started_at=self.start)

        operation.refresh_from_db()
        self.assertEqual(operation.status, Status.ASSIGNED)
        self.assertIsNone(operation.actual_started_at)
        self.assertEqual(
            self.container_status(), ContainerStatus.EMPTY_IN_STORAGE
        )
        self.assertEqual(OperationHistory.objects.count(), history_count)
        self.assertEqual(ContainerMovement.objects.count(), 0)

    def test_complete_is_rejected_when_container_status_was_changed(self):
        self.set_container_status(ContainerStatus.OUT_FOR_LOADING)
        operation = self.assigned(Type.PICKUP)
        start_operation(operation.pk, started_at=self.start)

        # Someone moves the container back by hand.
        change_container_status(
            container_id=self.container.pk,
            new_status=ContainerStatus.OUT_FOR_LOADING,
        )

        with self.assertRaises(ValidationError):
            complete_operation(operation.pk, ended_at=self.end)

        operation.refresh_from_db()
        self.assertEqual(operation.status, Status.IN_PROGRESS)
        self.assertEqual(
            self.container_status(), ContainerStatus.OUT_FOR_LOADING
        )

    # ---- operations without a rule leave the container alone -----------

    def test_operations_without_a_rule_do_not_touch_the_container(self):
        for flow, operation_type in (
            (Flow.EXPORT, Type.OTHER),
            (Flow.EXPORT, Type.TRANSFER),
            (Flow.IMPORT, Type.PICKUP),
        ):
            with self.subTest(flow=flow, operation_type=operation_type):
                operation = self.assigned(operation_type, flow=flow)
                start_operation(operation.pk, started_at=self.start)
                complete_operation(operation.pk, ended_at=self.end)

        self.assertEqual(
            self.container_status(), ContainerStatus.EMPTY_IN_STORAGE
        )
        self.assertEqual(ContainerMovement.objects.count(), 0)

    def test_cancel_does_not_touch_the_container(self):
        operation = self.assigned(Type.DELIVERY)

        cancel_operation(operation.pk)

        self.assertEqual(
            self.container_status(), ContainerStatus.EMPTY_IN_STORAGE
        )
        entry = self.last_history(operation)
        self.assertIsNone(entry.container_status_before)
        self.assertIsNone(entry.container_status_after)