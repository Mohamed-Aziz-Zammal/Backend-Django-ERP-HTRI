from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from core.roles import DATA_ENTRY, DISPATCHER, PLANNER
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
            username=f"DEMO-AZIZ-{role or 'user'}",
            password="not-a-real-password",
            is_superuser=superuser,
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        self.client.force_login(user)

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

    def test_writing_is_not_allowed_yet(self):
        self.login(PLANNER)
        response = self.client.post(self.list_url, {})
        self.assertEqual(response.status_code, 405)