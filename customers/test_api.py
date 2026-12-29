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

    def test_search_permissions(self):
        query = {"search": "Beta"}
        self.assertEqual(self.client.get(self.list_url, query).status_code, 403)
        for role in (PLANNER, DISPATCHER, FLEET_MANAGER):
            self.login(role)
            self.assertEqual(self.client.get(self.list_url, query).status_code, 403)
        self.login(superuser=True)
        self.assertEqual(self.client.get(self.list_url, query).json()["count"], 1)

    def test_search_fields_and_phone_formatting(self):
        self.login(DATA_ENTRY)
        target = Customer.objects.create(name="DEMO-AZIZ-Carthage Export", code="DEMO-AZIZ-X7",
                                         phone="+216 71 000 002", email="DEMO-AZIZ-contact@example.test")
        for term in ("  cARthage ex ", "x7", "71000", "71-000", "CONTACT@ex"):
            with self.subTest(term=term):
                data = self.client.get(self.list_url, {"search": term}).json()
                self.assertEqual([row["id"] for row in data["results"]], [target.pk])
        for term in ("Tunis", "%", "_", "missing"):
            self.assertEqual(self.client.get(self.list_url, {"search": term}).json()["count"], 0)

    def test_search_precedes_pagination_and_keeps_order(self):
        self.login(DATA_ENTRY)
        for index in range(26):
            Customer.objects.create(name=f"DEMO-AZIZ-Alpha-{index:02}")
        self.assertEqual(self.client.get(self.list_url, {"search": "  "}).json()["count"], 27)
        result = self.client.get(self.list_url, {"search": "beta"}).json()
        self.assertEqual(result["results"][0]["id"], self.customer.id)
        first = self.client.get(self.list_url, {"search": "alpha"}).json()
        self.assertEqual(first["count"], 26)
        self.assertIn("search=alpha", first["next"])
        last = self.client.get(self.list_url, {"search": "alpha", "page": 2}).json()
        self.assertEqual([row["name"] for row in last["results"]], ["DEMO-AZIZ-Alpha-25"])

    def test_search_only_applies_to_lists_and_rejects_invalid_terms(self):
        self.login(DATA_ENTRY)
        self.assertEqual(self.client.get(self.detail_url, {"search": "missing"}).status_code, 200)
        for term in ("x" * 255, "a\x00b"):
            response = self.client.get(self.list_url, {"search": term})
            self.assertEqual(response.status_code, 400)
            self.assertIn("search", response.json())
