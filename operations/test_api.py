import json
from unittest.mock import patch

from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER
from operations.models import OperationHistory, TransportOperation
from operations.serializers import TransportOperationSerializer
from operations.tests import OperationTestBase


class OperationReadApiTests(OperationTestBase):

    def setUp(self):
        super().setUp()
        self.operation = self.build()
        self.operation.save()
        self.list_url = reverse("operation-list")
        self.detail_url = reverse("operation-detail", args=[self.operation.pk])

    def login(self, role=None, superuser=False):
        user = get_user_model().objects.create_user(
            email=f"DEMO-AZIZ-op-read-{'admin' if superuser else role or 'user'}@example.test",
            username=f"DEMO-AZIZ-{role or 'user'}",
            password="not-a-real-password",
            is_superuser=superuser,
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def assert_list_status(self, expected):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, expected)

    def test_anonymous_is_rejected(self):
        self.assert_list_status(403)

    def test_user_without_role_is_rejected(self):
        self.login()
        self.assert_list_status(403)

    def test_data_entry_is_rejected(self):
        self.login(DATA_ENTRY)
        self.assert_list_status(403)

    def test_planner_can_list(self):
        self.login(PLANNER)
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 1)

    def test_dispatcher_can_list(self):
        self.login(DISPATCHER)
        self.assert_list_status(200)

    def test_superuser_can_list(self):
        self.login(superuser=True)
        self.assert_list_status(200)

    def test_detail_returns_readable_fields(self):
        self.login(PLANNER)
        data = self.client.get(self.detail_url).json()

        self.assertEqual(data["bt_number"], self.operation.bt_number)
        self.assertEqual(data["container_number"], "DEMO-AZIZ-CONT-001")
        self.assertEqual(data["booking_reference"], "DEMO-AZIZ-BKG-001")
        self.assertIsNone(data["driver_name"])

    def test_legacy_operation_returns_null_booking_reference(self):
        self.operation.booking_container = None
        self.operation.save()
        self.login(PLANNER)

        data = self.client.get(self.detail_url).json()

        self.assertIsNone(data["booking_reference"])

    def test_other_writes_remain_unavailable(self):
        self.login(PLANNER)
        self.assertEqual(self.client.post(self.detail_url, {}).status_code, 405)
        for url in (self.list_url, self.detail_url):
            for method in ("put", "patch", "delete"):
                with self.subTest(url=url, method=method):
                    self.assertEqual(getattr(self.client, method)(url).status_code, 405)


class OperationCreateApiTests(OperationTestBase):
    def setUp(self):
        super().setUp()
        self.url = reverse("operation-list")
        self.payload = {
            "booking_container": self.booking_container.pk,
            "flow": "EXPORT",
            "operation_type": "DELIVERY",
            "planned_start_at": self.start.isoformat(),
        }

    def login(self, *roles, superuser=False):
        name = "-".join(roles) or "user"
        user = get_user_model().objects.create_user(
            email=f"DEMO-AZIZ-op-write-{'admin' if superuser else name}@example.test",
            username=f"DEMO-AZIZ-{name}", is_superuser=superuser,
        )
        for role in roles:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)
        return user

    def post(self, data, **headers):
        return self.client.post(self.url, json.dumps(data), content_type="application/json", **headers)

    def assert_rejected(self, data, field=None, status=400):
        response = self.post(data)
        self.assertEqual(response.status_code, status)
        if field:
            self.assertIn(field, response.json())
        self.assertFalse(TransportOperation.objects.exists())
        self.assertFalse(OperationHistory.objects.exists())

    def test_rejected_roles(self):
        self.assert_rejected(self.payload, status=403)
        for roles in ((), (DATA_ENTRY,), (DISPATCHER,), (FLEET_MANAGER,)):
            with self.subTest(roles=roles):
                self.login(*roles)
                self.assert_rejected(self.payload, status=403)
                expected = 200 if DISPATCHER in roles else 403
                self.assertEqual(self.client.get(self.url).status_code, expected)

    def test_allowed_roles_and_response(self):
        for roles, admin in (((PLANNER,), False), ((PLANNER, DISPATCHER), False), ((), True)):
            with self.subTest(roles=roles, superuser=admin):
                user = self.login(*roles, superuser=admin)
                response = self.post(self.payload)
                self.assertEqual(response.status_code, 201)
                operation = TransportOperation.objects.get(pk=response.json()["id"])
                self.assertEqual(response.json(), TransportOperationSerializer(operation).data)
                detail = reverse("operation-detail", args=[operation.pk])
                self.assertEqual(response.json(), self.client.get(detail).json())
                self.assertEqual(operation.history.get().changed_by, user)
                self.assertEqual(operation.container, self.container)
                self.assertEqual(operation.status, "PLANNED")
                self.assertEqual(operation.rotations, 1)
                self.assertEqual(operation.departure, "")
                self.assertEqual(operation.destination, "")

    def test_session_csrf(self):
        self.client = Client(enforce_csrf_checks=True)
        self.login(PLANNER)
        self.assert_rejected(self.payload, status=403)
        self.client.get("/api/v1/auth/csrf/")
        token = self.client.cookies["csrftoken"].value
        self.assertEqual(self.post(self.payload, HTTP_X_CSRFTOKEN="invalid").status_code, 403)
        self.assertFalse(TransportOperation.objects.exists())
        self.assertFalse(OperationHistory.objects.exists())
        extra = {"departure": "DEMO-AZIZ-A", "destination": "DEMO-AZIZ-B", "rotations": 2}
        response = self.post({**self.payload, **extra}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201)
        operation = TransportOperation.objects.get()
        for field, value in extra.items():
            self.assertEqual(getattr(operation, field), value)

    def test_missing_and_null_required_fields(self):
        self.login(PLANNER)
        for field in self.payload:
            with self.subTest(field=field):
                data = self.payload.copy()
                del data[field]
                self.assert_rejected(data, field)
                self.assert_rejected({**data, field: None}, field)

    def test_invalid_values(self):
        self.login(PLANNER)
        for field, values in {
            "booking_container": [-1, True, 1.5, "invalid"],
            "flow": ["invalid"],
            "operation_type": ["invalid"],
            "planned_start_at": ["invalid"],
            "departure": ["X" * 256, 42],
            "destination": ["X" * 256, False],
            "rotations": [0, -1, 1.5, 1.0, True, "2", "invalid", None],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assert_rejected({**self.payload, field: value}, field)

    def test_forbidden_and_unknown_fields(self):
        self.login(PLANNER)
        for field in (
            "id", "bt_number", "container", "status", "vehicle", "driver", "trailer",
            "planned_end_at", "actual_started_at", "actual_ended_at", "created_at",
            "updated_at", "changed_by", "unexpected", "rotatons",
        ):
            for value in (None, "", "PLANNED"):
                with self.subTest(field=field, value=value):
                    self.assert_rejected({**self.payload, field: value}, field)
        self.assert_rejected({**self.payload, "container": self.container.pk}, "container")

    def test_non_object_json(self):
        self.login(PLANNER)
        for data in ([], [self.payload], "invalid", 42, True, None):
            with self.subTest(data=data):
                self.assert_rejected(data)

    def test_existing_bt_fails_final_model_validation(self):
        self.login(PLANNER)
        existing = self.build(bt_number="BT-2026-000042")
        existing.save()
        before = TransportOperation.objects.values().get()
        with patch("operations.services._operation_bt_number", return_value=existing.bt_number):
            response = self.post(self.payload)
        self.assertEqual(response.status_code, 400)
        self.assertIn("bt_number", response.json())
        self.assertEqual(TransportOperation.objects.values().get(), before)
        self.assertFalse(OperationHistory.objects.exists())
