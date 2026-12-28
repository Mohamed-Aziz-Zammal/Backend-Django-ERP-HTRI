
from unittest.mock import patch

from accounts.testing import force_session
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from .models import Container, ContainerMovement
from .services import change_container_status


class ContainerStatusTests(TestCase):

    def setUp(self):
        self.container = Container.objects.create(
            container_number="TEST-CONTAINER-001",
            container_type="20GP"
        )

    def change_status(self, new_status):
        return change_container_status(
            container_id=self.container.pk,
            new_status=new_status,
            notes="Test movement"
        )

    def test_forward_transitions(self):
        transitions = [
            Container.Status.OUT_FOR_LOADING,
            Container.Status.LOADED,
            Container.Status.SHIPPED,
        ]

        for expected_status in transitions:
            movement = self.change_status(expected_status)

            self.container.refresh_from_db()

            self.assertEqual(self.container.status, expected_status)
            self.assertEqual(movement.new_status, expected_status)

        self.assertEqual(
            ContainerMovement.objects.filter(
                container=self.container
            ).count(),
            3
        )

    def test_backward_transitions(self):
        self.container.status = Container.Status.SHIPPED
        self.container.save(update_fields=["status"])

        transitions = [
            Container.Status.LOADED,
            Container.Status.OUT_FOR_LOADING,
            Container.Status.EMPTY_IN_STORAGE,
        ]

        for expected_status in transitions:
            movement = self.change_status(expected_status)

            self.container.refresh_from_db()

            self.assertEqual(self.container.status, expected_status)
            self.assertEqual(movement.new_status, expected_status)

        self.assertEqual(
            ContainerMovement.objects.filter(
                container=self.container
            ).count(),
            3
        )

    def test_direct_transition_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.change_status(Container.Status.LOADED)

        self.container.refresh_from_db()

        self.assertEqual(
            self.container.status,
            Container.Status.EMPTY_IN_STORAGE
        )
        self.assertEqual(ContainerMovement.objects.count(), 0)

    def test_same_status_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.change_status(Container.Status.EMPTY_IN_STORAGE)

        self.assertEqual(ContainerMovement.objects.count(), 0)

    def test_invalid_new_status_is_rejected(self):
        with self.assertRaises(ValidationError):
            self.change_status("INVALID_STATUS")

        self.assertEqual(ContainerMovement.objects.count(), 0)

    def test_invalid_current_status_is_rejected(self):
        self.container.status = "INVALID_STATUS"
        self.container.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            self.change_status(Container.Status.OUT_FOR_LOADING)

        self.assertEqual(ContainerMovement.objects.count(), 0)

    def test_nonexistent_container_is_rejected(self):
        with self.assertRaises(ValidationError):
            change_container_status(
                container_id=999999,
                new_status=Container.Status.OUT_FOR_LOADING
            )

    @patch(
        "logistics.services.ContainerMovement.objects.create",
        side_effect=RuntimeError("Simulated database error")
    )
    def test_status_update_is_rolled_back_if_movement_fails(
        self,
        mocked_create
    ):
        with self.assertRaises(RuntimeError):
            self.change_status(Container.Status.OUT_FOR_LOADING)

        self.container.refresh_from_db()

        self.assertEqual(
            self.container.status,
            Container.Status.EMPTY_IN_STORAGE
        )
        self.assertEqual(ContainerMovement.objects.count(), 0)
        mocked_create.assert_called_once()


class ContainerAdminTests(TestCase):

    def setUp(self):
        User = get_user_model()

        self.user = User.objects.create_superuser(
            username="admin_test",
            email="admin_test@example.com",
            password="TestPassword123!"
        )

        force_session(self.client, self.user)

        self.container = Container.objects.create(
            container_number="ADMIN-CONTAINER-001",
            container_type="40HC"
        )

        self.changelist_url = reverse(
            "admin:logistics_container_changelist"
        )

    def test_status_is_readonly_in_container_admin(self):
        container_admin = admin.site._registry[Container]

        request = RequestFactory().get("/")
        request.user = self.user

        form = container_admin.get_form(
            request,
            obj=self.container
        )

        self.assertNotIn("status", form.base_fields)
        self.assertIn("status", container_admin.readonly_fields)

    def test_advance_status_action(self):
        response = self.client.post(
            self.changelist_url,
            {
                "action": "advance_status",
                "_selected_action": [str(self.container.pk)],
                "index": "0",
            }
        )

        self.container.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.container.status,
            Container.Status.OUT_FOR_LOADING
        )

        movement = ContainerMovement.objects.get(
            container=self.container
        )

        self.assertEqual(
            movement.previous_status,
            Container.Status.EMPTY_IN_STORAGE
        )
        self.assertEqual(
            movement.new_status,
            Container.Status.OUT_FOR_LOADING
        )
        self.assertEqual(movement.created_by, self.user)

    def test_revert_status_action(self):
        self.container.status = Container.Status.SHIPPED
        self.container.save(update_fields=["status"])

        response = self.client.post(
            self.changelist_url,
            {
                "action": "revert_status",
                "_selected_action": [str(self.container.pk)],
                "index": "0",
            }
        )

        self.container.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.container.status,
            Container.Status.LOADED
        )

        movement = ContainerMovement.objects.get(
            container=self.container
        )

        self.assertEqual(
            movement.previous_status,
            Container.Status.SHIPPED
        )
        self.assertEqual(
            movement.new_status,
            Container.Status.LOADED
        )
        self.assertEqual(movement.created_by, self.user)

    def test_container_movement_is_readonly_in_admin(self):
        movement = ContainerMovement.objects.create(
            container=self.container,
            previous_status=Container.Status.EMPTY_IN_STORAGE,
            new_status=Container.Status.OUT_FOR_LOADING,
            created_by=self.user,
            notes="Test movement"
        )

        movement_admin = admin.site._registry[ContainerMovement]

        request = RequestFactory().get("/")
        request.user = self.user

        self.assertFalse(
            movement_admin.has_add_permission(request)
        )
        self.assertFalse(
            movement_admin.has_change_permission(request, movement)
        )
        self.assertFalse(
            movement_admin.has_delete_permission(request, movement)
        )
