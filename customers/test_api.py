from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER

from .models import Customer


class CustomerReadApiTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(
            name="DEMO-AZIZ-Beta",
            code="DEMO-AZIZ-001",
            phone="DEMO-AZIZ-123",
            email="DEMO-AZIZ-beta@example.com",
            address="DEMO-AZIZ-Tunis",
        )
        self.list_url = reverse("customer-list")
        self.detail_url = reverse("customer-detail", args=[self.customer.pk])
        self.assertEqual(self.list_url, "/api/v1/customers/")
        self.assertEqual(self.detail_url, f"/api/v1/customers/{self.customer.pk}/")

    def login(self, role=None, superuser=False):
        user = get_user_model().objects.create_user(
            email=f"DEMO-AZIZ-customer-{'admin' if superuser else role or 'user'}@example.test",
            username=f"DEMO-AZIZ-{role or 'user'}",
            is_superuser=superuser,
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def assert_access(self, status):
        for url in (self.list_url, self.detail_url):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, status)

    def test_anonymous_is_rejected(self):
        self.assert_access(403)

    def test_user_without_role_is_rejected(self):
        self.login()
        self.assert_access(403)

    def test_other_roles_are_rejected(self):
        for role in (PLANNER, DISPATCHER, FLEET_MANAGER):
            with self.subTest(role=role):
                self.login(role)
                self.assert_access(403)

    def test_data_entry_can_read(self):
        self.login(DATA_ENTRY)
        self.assert_access(200)

    def test_superuser_can_read(self):
        self.login(superuser=True)
        self.assert_access(200)

    def test_detail_fields(self):
        self.login(DATA_ENTRY)
        customer = self.customer
        self.assertEqual(self.client.get(self.detail_url).json(), {
            "id": customer.pk,
            "name": customer.name,
            "code": customer.code,
            "phone": customer.phone,
            "email": customer.email,
            "address": customer.address,
            "created_at": timezone.localtime(customer.created_at).isoformat(),
        })

    def test_post_returns_created_record(self):
        self.login(DATA_ENTRY)
        response = self.client.post(self.list_url, {"name": "DEMO-AZIZ-New"})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['name'], 'DEMO-AZIZ-New')
        self.assertEqual(Customer.objects.count(), 2)

    def test_list_ordered_by_name_then_id(self):
        self.login(DATA_ENTRY)
        first = Customer.objects.create(name="DEMO-AZIZ-Alpha")
        second = Customer.objects.create(name=first.name)
        data = self.client.get(self.list_url).json()
        self.assertEqual(data["count"], 3)
        self.assertEqual(
            [row["id"] for row in data["results"]],
            [first.pk, second.pk, self.customer.pk],
        )

    def test_null_code_is_returned(self):
        self.login(DATA_ENTRY)
        customer = Customer.objects.create(name="DEMO-AZIZ-NoCode")
        url = reverse("customer-detail", args=[customer.pk])
        self.assertIsNone(self.client.get(url).json()["code"])
