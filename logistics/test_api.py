from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER
from customers.models import Customer

from .models import Booking, BookingContainer, Container, Dossier
from .services import change_container_status


class LogisticsReadApiTests(TestCase):
    @classmethod
    def create_records(cls, number):
        prefix = f"DEMO-AZIZ-{number:02d}"
        customer = Customer.objects.create(name=f"{prefix}-Client")
        dossier = Dossier.objects.create(dossier_reference=f"{prefix}-DOS", customer=customer)
        booking = Booking.objects.create(booking_reference=f"{prefix}-BKG", dossier=dossier)
        container = Container.objects.create(
            container_number=f"{prefix}-CONT", container_type="20GP"
        )
        link = BookingContainer.objects.create(
            booking=booking, container=container, seal_number=f"{prefix}-SEAL"
        )
        movement = change_container_status(
            container_id=container.pk,
            new_status=Container.Status.OUT_FOR_LOADING,
            user=cls.author,
            notes=f"{prefix}-Movement",
        )
        container.refresh_from_db()
        return {
            "dossier": dossier,
            "booking": booking,
            "booking-container": link,
            "container": container,
            "container-movement": movement,
        }

    @classmethod
    def setUpTestData(cls):
        cls.author = get_user_model().objects.create_user(
            username="DEMO-AZIZ-author",
            email="DEMO-AZIZ-log-author@example.test",
        )
        cls.records = cls.create_records(1)

    def login(self, role=None, superuser=False):
        user = get_user_model().objects.create_user(
            email=f"DEMO-AZIZ-log-{'admin' if superuser else role or 'user'}@example.test",
            username=f"DEMO-AZIZ-{role or 'user'}", is_superuser=superuser
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def assert_access(self, status):
        for name, record in self.records.items():
            url = f"/api/v1/{name}s/"
            with self.subTest(resource=name, action="list"):
                self.assertEqual(reverse(f"{name}-list"), url)
                self.assertEqual(self.client.get(url).status_code, status)
            with self.subTest(resource=name, action="detail"):
                detail = f"{url}{record.pk}/"
                self.assertEqual(reverse(f"{name}-detail", args=[record.pk]), detail)
                self.assertEqual(self.client.get(detail).status_code, status)

    def test_anonymous_is_rejected(self):
        self.assert_access(403)

    def test_user_without_role_is_rejected(self):
        self.login()
        self.assert_access(403)

    def test_fleet_manager_is_rejected(self):
        self.login(FLEET_MANAGER)
        self.assert_access(403)

    def test_allowed_roles_can_read(self):
        for role in (DATA_ENTRY, PLANNER, DISPATCHER):
            with self.subTest(role=role):
                self.login(role)
                self.assert_access(200)

    def test_superuser_can_read(self):
        self.login(superuser=True)
        self.assert_access(200)

    def test_detail_fields(self):
        self.login(PLANNER)
        dossier = self.records["dossier"]
        booking = self.records["booking"]
        link = self.records["booking-container"]
        container = self.records["container"]
        movement = self.records["container-movement"]
        expected = {
            "dossier": {
                "id": dossier.pk,
                "booking": booking.pk,
                "booking_reference": booking.booking_reference,
                "booking_created_at": timezone.localtime(booking.created_at).isoformat(),
                "is_locked": False,
                "dossier_reference": dossier.dossier_reference,
                "customer": dossier.customer_id,
                "customer_name": dossier.customer.name,
                "created_at": timezone.localtime(dossier.created_at).isoformat(),
            },
            "booking": {
                "id": booking.pk,
                "dossier_created_at": timezone.localtime(dossier.created_at).isoformat(),
                "is_locked": False,
                "booking_reference": booking.booking_reference,
                "dossier": dossier.pk,
                "dossier_reference": dossier.dossier_reference,
                "customer": dossier.customer_id,
                "customer_name": dossier.customer.name,
                "created_at": timezone.localtime(booking.created_at).isoformat(),
            },
            "booking-container": {
                "id": link.pk,
                "dossier": dossier.pk,
                "dossier_reference": dossier.dossier_reference,
                "customer": dossier.customer_id,
                "customer_name": dossier.customer.name,
                "booking": booking.pk,
                "booking_reference": booking.booking_reference,
                "container": container.pk,
                "container_number": container.container_number,
                "container_type": container.container_type,
                "container_status": "OUT_FOR_LOADING",
                "container_status_label": "Sorti pour chargement",
                "seal_number": link.seal_number,
                "assigned_at": timezone.localtime(link.assigned_at).isoformat(),
            },
            "container": {
                "id": container.pk,
                "booking_count": 1,
                "container_number": container.container_number,
                "container_type": container.container_type,
                "status": "OUT_FOR_LOADING",
                "status_label": "Sorti pour chargement",
                "status_updated_at": timezone.localtime(container.status_updated_at).isoformat(),
                "created_at": timezone.localtime(container.created_at).isoformat(),
            },
            "container-movement": {
                "id": movement.pk,
                "container": container.pk,
                "container_number": container.container_number,
                "previous_status": "EMPTY_IN_STORAGE",
                "previous_status_label": "Vide au dépôt",
                "new_status": "OUT_FOR_LOADING",
                "new_status_label": "Sorti pour chargement",
                "moved_at": timezone.localtime(movement.moved_at).isoformat(),
                "created_by": self.author.pk,
                "created_by_username": self.author.username,
                "notes": movement.notes,
            },
        }
        for name, body in expected.items():
            with self.subTest(resource=name):
                url = reverse(f"{name}-detail", args=[body["id"]])
                self.assertEqual(self.client.get(url).json(), body)

    def test_movement_without_author(self):
        self.login(DISPATCHER)
        movement = change_container_status(
            container_id=self.records["container"].pk, new_status=Container.Status.LOADED
        )
        url = reverse("container-movement-detail", args=[movement.pk])
        data = self.client.get(url).json()
        self.assertIsNone(data["created_by"])
        self.assertIsNone(data["created_by_username"])

    def test_status_input_is_rejected_without_changes(self):
        self.login(DATA_ENTRY)
        container = self.records["container"]
        for name in self.records:
            with self.subTest(resource=name):
                response = self.client.post(reverse(f"{name}-list"), {"status": "LOADED"})
                self.assertEqual(response.status_code, 405 if name == "container-movement" else 400)
        for record in self.records.values():
            self.assertEqual(type(record).objects.count(), 1)
        container.refresh_from_db()
        self.assertEqual(container.status, Container.Status.OUT_FOR_LOADING)

    def list_query_count(self, name, rows):
        url = reverse(f"{name}-list")
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["results"]), rows)
        return len(queries)

    def test_list_query_counts_are_constant(self):
        self.login(DATA_ENTRY)
        baseline = {name: self.list_query_count(name, 1) for name in self.records}
        for number in range(2, 11):
            self.create_records(number)
        for name, count in baseline.items():
            with self.subTest(resource=name):
                ten_rows = self.list_query_count(name, 10)
                print(f"{name} queries: 1 row = {count}, 10 rows = {ten_rows}")
                self.assertEqual(ten_rows, count)
