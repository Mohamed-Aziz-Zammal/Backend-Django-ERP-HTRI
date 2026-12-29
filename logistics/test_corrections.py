from concurrent.futures import ThreadPoolExecutor
from threading import Event

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from accounts.testing import force_session
from core.roles import DATA_ENTRY, PLANNER
from customers.models import Customer
from operations.services import cancel_operation, create_operation
from .models import Booking, BookingContainer, Container, Dossier
from .services import lock_booking


class Fixture:
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="DEMO-AZIZ-Editor", email="demo-aziz-editor@example.test")
        self.customer = Customer.objects.create(name="DEMO-AZIZ-Client", code="DEMO-AZIZ-Secret")
        self.dossier = Dossier.objects.create(customer=self.customer, dossier_reference="DEMO-AZIZ-D1")
        self.booking = Booking.objects.create(dossier=self.dossier, booking_reference="DEMO-AZIZ-B1")
        self.links = [BookingContainer.objects.create(
            booking=self.booking, container=Container.objects.create(container_number=f"DEMO-AZIZ-N{i}"),
            seal_number=f"DEMO-AZIZ-S{i}") for i in range(2)]
        self.url = f"/api/v1/dossiers/{self.dossier.pk}/corrections/"
        self.body = dict(dossier_reference="DEMO-AZIZ-D2", booking_reference="DEMO-AZIZ-B2",
                         booking_id=self.booking.pk, seals=[dict(id=self.links[1].pk, seal_number="")])

    def create_bt(self):
        return create_operation(booking_container=self.links[0], flow="EXPORT", operation_type="DELIVERY",
                                planned_start_at=timezone.now(), changed_by=self.user)


class CorrectionTests(Fixture, TestCase):
    def login(self, role=DATA_ENTRY):
        self.user.is_superuser = role == "admin"
        self.user.save()
        self.user.groups.set([Group.objects.get_or_create(name=role)[0]])
        force_session(self.client, self.user)

    def put(self, expected, **changes):
        response = self.client.put(self.url, {**self.body, **changes}, content_type="application/json")
        self.assertEqual(response.status_code, expected, response.content)
        return response.json()

    def test_roles_and_atomic_edit(self):
        self.put(403)
        self.login(PLANNER)
        self.put(403)
        self.login()
        self.put(400, customer=self.customer.pk)
        self.put(400, booking_id=None)
        self.put(400, seals=self.body["seals"] * 2)
        self.put(400, seals=[dict(id=999999, seal_number="")])
        self.dossier.refresh_from_db()
        self.assertEqual(self.dossier.dossier_reference, "DEMO-AZIZ-D1")
        self.assertEqual(self.put(200)["booking_reference"], "DEMO-AZIZ-B2")
        self.assertEqual(list(BookingContainer.objects.order_by("pk").values_list(
            "seal_number", flat=True)), ["DEMO-AZIZ-S0", ""])

    def test_parent_changes_and_duplicate_reference_roll_back(self):
        self.login()
        other = Customer.objects.create(name="DEMO-AZIZ-Other")
        dossier = Dossier.objects.create(customer=other, dossier_reference="DEMO-AZIZ-D3")
        for resource, obj, values in [
            ("dossiers", self.dossier, dict(customer=other.pk, dossier_reference="DEMO-AZIZ-D2")),
            ("bookings", self.booking, dict(dossier=dossier.pk, booking_reference="DEMO-AZIZ-B2")),
        ]:
            response = self.client.put(f"/api/v1/{resource}/{obj.pk}/", values, content_type="application/json")
            self.assertEqual(response.status_code, 400)
        Booking.objects.create(dossier=dossier, booking_reference="DEMO-AZIZ-B2")
        self.put(400)
        self.dossier.refresh_from_db()
        self.assertEqual(self.dossier.dossier_reference, "DEMO-AZIZ-D1")
        self.assertEqual(self.dossier.customer_id, self.customer.pk)

    def test_admin_rechecks_lock(self):
        from django.contrib.admin import site
        from django.core.exceptions import PermissionDenied
        from .admin import BookingContainerAdmin, DossierAdmin

        self.create_bt()
        with self.assertRaises(PermissionDenied):
            DossierAdmin(Dossier, site).save_model(None, self.dossier, None, True)
        with self.assertRaises(PermissionDenied):
            BookingContainerAdmin(BookingContainer, site).delete_model(None, self.links[1])

    def test_unbooked(self):
        self.login("admin")
        row = Dossier.objects.create(customer=self.customer, dossier_reference="DEMO-AZIZ-D0")
        self.url = f"/api/v1/dossiers/{row.pk}/corrections/"
        self.body = dict(dossier_reference="DEMO-AZIZ-D3", booking_id=None, seals=[])
        self.assertIsNone(self.put(200)["booking"])

    def test_search_and_scope(self):
        self.login()
        for resource in ["bookings", "dossiers"]:
            for term in ["-n1", "-s0", "-d1", "-b1", "client", "secret"]:
                result = self.client.get(f"/api/v1/{resource}/", {"search": term}).json()
                self.assertEqual(result["count"], 1, term)
        url = "/api/v1/booking-containers/"
        self.assertEqual(self.client.get(url, {"booking": "x"}).status_code, 400)
        self.assertEqual(self.client.get(url, {"booking": self.booking.pk}).json()["count"], 2)
        self.assertEqual(self.client.get(url, {"booking": 999999}).json()["count"], 0)
        self.login(PLANNER)
        self.assertEqual(self.client.get("/api/v1/bookings/?search=secret").json()["count"], 0)

    def test_lock_includes_other_links_and_superuser(self):
        self.login()
        bt = self.create_bt()
        self.put(400)
        self.login("admin")
        link = self.links[1]
        for resource, obj, values in [
            ("dossiers", self.dossier, dict(customer=self.customer.pk, dossier_reference="DEMO-AZIZ-D2")),
            ("bookings", self.booking, dict(dossier=self.dossier.pk, booking_reference="DEMO-AZIZ-B2")),
            ("containers", link.container, dict(container_number="DEMO-AZIZ-New")),
            ("booking-containers", link, dict(booking=self.booking.pk, container=link.container_id)),
        ]:
            path = f"/api/v1/{resource}/{obj.pk}/"
            if resource in ("dossiers", "bookings"):
                self.assertTrue(self.client.get(path).json()["is_locked"])
            self.assertEqual(self.client.put(path, values, content_type="application/json").status_code, 400)
            self.assertEqual(self.client.delete(path).status_code, 400)
        values["container"] = Container.objects.create(container_number="DEMO-AZIZ-N3").pk
        self.assertEqual(self.client.post("/api/v1/booking-containers/", values,
                                          content_type="application/json").status_code, 400)
        cancel_operation(bt.pk, changed_by=self.user)
        self.put(400)
        self.assertEqual(self.booking.booking_containers.count(), 2)


class ConcurrentCorrectionTests(Fixture, TransactionTestCase):
    def test_pending_operation_blocks_correction(self):
        started = Event()

        def attempt():
            try:
                with transaction.atomic():
                    started.set()
                    lock_booking(self.booking.pk)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                self.create_bt()
                result = pool.submit(attempt)
                self.assertTrue(started.wait(5))
                with self.assertRaises(TimeoutError):
                    result.result(timeout=0.2)
            with self.assertRaisesMessage(ValidationError, "bon de transport"):
                result.result(timeout=5)
