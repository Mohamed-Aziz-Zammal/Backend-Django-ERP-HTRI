from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from accounts.testing import force_session
from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER
from customers.models import Customer

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier


class ContainerSearchTests(TestCase):
    containers = "/api/v1/containers/"
    history = "/api/v1/booking-containers/"

    @classmethod
    def setUpTestData(cls):
        cls.box = Container.objects.create(container_number="DEMO-AZIZ-Z 123-45")
        cls.empty = Container.objects.create(container_number="DEMO-AZIZ-Free")
        Container.objects.bulk_create([
            Container(container_number=f"DEMO-AZIZ-A{i:02}") for i in range(26)
        ])
        for i in (1, 2):
            customer = Customer.objects.create(name=f"DEMO-AZIZ-Transit{i}", code=f"DEMO-AZIZ-Key{i}")
            dossier = Dossier.objects.create(customer=customer, dossier_reference=f"DEMO-AZIZ-File{i}")
            booking = Booking.objects.create(dossier=dossier, booking_reference=f"DEMO-AZIZ-Order{i}")
            BookingContainer.objects.create(booking=booking, container=cls.box,
                                            seal_number="DEMO-AZIZ-Seal1" if i == 1 else "")

    def login(self, role=DATA_ENTRY):
        user = get_user_model().objects.create_user(
            username=f"DEMO-AZIZ-{role}", email=f"demo-aziz-{role}@example.test",
            is_superuser=role == "admin",
        )
        if not user.is_superuser:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def test_search_before_pagination_and_total_bookings(self):
        self.login()
        self.assertEqual(self.client.get(self.containers).json()["count"], 28)
        for term in ["z12345", " Z 123-45 ", "z-123 45", "seal1", "file2", "order1", "Transit", "key1"]:
            with self.subTest(term=term):
                result = self.client.get(self.containers, {"search": term}).json()
                self.assertEqual(result["count"], 1)
                self.assertEqual(result["results"][0]["id"], self.box.pk)
                self.assertEqual(result["results"][0]["booking_count"], 2)
        self.assertEqual(self.client.get(self.containers, {"search": "%"}).json()["count"], 0)
        self.assertEqual(self.client.get(self.containers, {"search": "a" * 255}).status_code, 400)

    def test_associations_keep_their_own_customer_and_seal(self):
        self.login()
        items = self.client.get(self.history, {"container": self.box.pk}).json()["results"]
        self.assertEqual([(row["customer_name"], row["dossier_reference"], row["booking_reference"],
                           row["seal_number"]) for row in items], [
            ("DEMO-AZIZ-Transit2", "DEMO-AZIZ-File2", "DEMO-AZIZ-Order2", ""),
            ("DEMO-AZIZ-Transit1", "DEMO-AZIZ-File1", "DEMO-AZIZ-Order1", "DEMO-AZIZ-Seal1"),
        ])
        filters = {"container": self.box.pk, "booking": items[1]["booking"]}
        self.assertEqual(self.client.get(self.history, filters).json()["results"], items[1:])
        self.assertFalse(ContainerMovement.objects.exists())

    def test_empty_and_invalid_filter(self):
        self.login()
        detail = self.client.get(f"{self.containers}{self.empty.pk}/").json()
        self.assertEqual(detail["booking_count"], 0)
        self.assertEqual(self.client.get(self.history, {"container": self.empty.pk}).json()["count"], 0)
        for value in ["", "0", "-1", "3.5", str(2**63)]:
            self.assertEqual(self.client.get(self.history, {"container": value}).status_code, 400)

    def test_access_and_private_customer_code(self):
        for role in (None, FLEET_MANAGER, PLANNER, DISPATCHER, DATA_ENTRY, "admin"):
            if role:
                self.login(role)
            result = self.client.get(self.containers, {"search": "Key1"})
            history = self.client.get(self.history, {"container": self.box.pk})
            if role in (None, FLEET_MANAGER):
                self.assertEqual(result.status_code, 403)
                self.assertEqual(history.status_code, 403)
            else:
                self.assertEqual(result.json()["count"], int(role in (DATA_ENTRY, "admin")))
                self.assertNotIn("customer_code", history.json()["results"][0])
            if role != "admin":
                self.assertEqual(self.client.delete(f"{self.containers}{self.empty.pk}/").status_code, 403)
        self.assertEqual(self.client.delete(f"{self.containers}{self.box.pk}/").status_code, 400)
        self.assertEqual(self.client.delete(f"{self.containers}{self.empty.pk}/").status_code, 204)
