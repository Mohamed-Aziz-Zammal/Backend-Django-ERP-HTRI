from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Event

from django.contrib import admin
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test import Client, RequestFactory, TestCase, TransactionTestCase
from django.utils import timezone

from accounts.testing import force_session
from core.roles import DATA_ENTRY, PLANNER
from customers.models import Customer
from fleet.models import Driver, Vehicle
from operations.models import TransportOperation
from operations.serializers import TransportOperationSerializer
from operations.services import assign_resources, complete_operation, create_operation, start_operation
from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier
from .services import correct_dossier, create_complete_dossier
from .test_corrections import Fixture


class WorkspaceAuditTests(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        self.user.groups.add(Group.objects.get_or_create(name=DATA_ENTRY)[0])
        force_session(self.client, self.user)

    def put(self, body, status, url=None):
        response = self.client.put(url or self.url, body, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def test_customer_snapshot_protects_concurrent_edit(self):
        url = f"/api/v1/customers/{self.customer.pk}/"
        original = dict(name=self.customer.name, code=self.customer.code, phone="", email="", address="")
        body = {**original, "phone": "71 000 001", "original": original}
        self.put(body, 200, url)
        self.assertIn("non_field_errors", self.put({**body, "address": "DEMO-AZIZ-Radès"}, 400, url))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.phone, "71 000 001")
        self.assertEqual(self.customer.address, "")

    def test_stale_seal_and_reference_do_not_overwrite_or_partially_save(self):
        original = dict(dossier_reference=self.dossier.dossier_reference,
                        booking_reference=self.booking.booking_reference)
        body = dict(self.body, original=original)
        seal = dict(self.body["seals"][0], original=self.links[1].seal_number)
        self.put({**original, "booking_id": self.booking.pk, "seals": [seal]}, 200)
        self.put({**body, "seals": [{**seal, "seal_number": "DEMO-AZIZ-New"}]}, 400)
        self.dossier.refresh_from_db()
        self.assertEqual(self.dossier.dossier_reference, original["dossier_reference"])
        self.put({**body, "seals": []}, 200)
        self.put(body, 400)

    def test_staff_with_model_permission_cannot_delete_customer_or_move_without_change(self):
        self.user.is_staff = True
        self.user.user_permissions.add(Permission.objects.get(codename="delete_customer"))
        request = RequestFactory().get("/")
        request.user = self.user
        self.assertTrue(self.user.has_perm("customers.delete_customer"))
        customers = admin.site._registry[Customer]
        self.assertFalse(customers.has_delete_permission(request, self.customer))
        self.assertNotIn("delete_selected", customers.get_actions(request))
        actions = admin.site._registry[Container].get_actions(request)
        self.assertNotIn("advance_status", actions)
        self.assertNotIn("revert_status", actions)
        self.user.is_superuser = True
        self.assertTrue(customers.has_delete_permission(request, self.customer))

    def test_correction_csrf_and_combined_roles(self):
        self.user.groups.add(Group.objects.get_or_create(name=PLANNER)[0])
        self.client = Client(enforce_csrf_checks=True)
        force_session(self.client, self.user)
        self.put(self.body, 403)
        self.assertEqual(self.client.get("/api/v1/operations/").status_code, 200)
        self.assertEqual(self.client.get("/api/v1/customers/").status_code, 200)
        token = self.client.get("/api/v1/auth/csrf/").json()["csrfToken"]
        response = self.client.put(self.url, self.body, content_type="application/json",
                                   HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)

    def test_ten_links_lock_through_completion_and_reuse_is_independent(self):
        for i in range(2, 10):
            BookingContainer.objects.create(booking=self.booking, container=Container.objects.create(
                container_number=f"DEMO-AZIZ-N{i}"))
        now = timezone.now()
        operation = create_operation(booking_container=self.links[0], flow="IMPORT", operation_type="TRANSFER",
                                     planned_start_at=now, changed_by=self.user)

        def verify(expected):
            operation.refresh_from_db()
            self.assertEqual(operation.status, expected)
            self.put(self.body, 400)
            self.assertTrue(self.client.get(f"/api/v1/bookings/{self.booking.pk}/").json()["is_locked"])

        verify("PLANNED")
        assign_resources(operation.pk, vehicle=Vehicle.objects.create(
            registration_number="DEMO-AZIZ-T7", vehicle_type="DEMO-AZIZ-Test"),
            driver=Driver.objects.create(full_name="DEMO-AZIZ-Driver"),
            planned_end_at=now + timedelta(hours=2), changed_by=self.user)
        verify("ASSIGNED")
        start_operation(operation.pk, started_at=now, changed_by=self.user)
        verify("IN_PROGRESS")
        complete_operation(operation.pk, ended_at=now + timedelta(hours=1), changed_by=self.user)
        verify("COMPLETED")
        dossier = Dossier.objects.create(customer=self.customer, dossier_reference="DEMO-AZIZ-Next")
        booking = Booking.objects.create(dossier=dossier, booking_reference="DEMO-AZIZ-Next")
        link = BookingContainer.objects.create(booking=booking, container=self.links[0].container)
        self.put(dict(dossier_reference=dossier.dossier_reference, booking_reference=booking.booking_reference,
                      booking_id=booking.pk, seals=[dict(id=link.pk, seal_number="DEMO-AZIZ-Reuse")]),
                 200, f"/api/v1/dossiers/{dossier.pk}/corrections/")
        link.refresh_from_db()
        self.assertEqual(link.seal_number, "DEMO-AZIZ-Reuse")
        self.assertEqual(BookingContainer.objects.get(pk=self.links[0].pk).seal_number, "DEMO-AZIZ-S0")
        self.assertFalse(ContainerMovement.objects.exists())


class CorrectionFirstTests(Fixture, TransactionTestCase):
    def test_two_identical_submissions_commit_once(self):
        ready = Barrier(2, timeout=10)

        def submit():
            try:
                ready.wait()
                create_complete_dossier(
                    customer={"name": "DEMO-AZIZ-Duplicate"},
                    dossier_reference="DEMO-AZIZ-Duplicate",
                    booking_reference="DEMO-AZIZ-Duplicate",
                    containers=[{"container": {"container_number": "DEMO-AZIZ-Dup"}, "seal_number": ""}],
                )
                return "created"
            except ValidationError:
                return "rejected"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(submit) for _ in range(2)]
            self.assertCountEqual([item.result(timeout=15) for item in results], ["created", "rejected"])
        self.assertEqual(Customer.objects.filter(name="DEMO-AZIZ-Duplicate").count(), 1)
        self.assertEqual(BookingContainer.objects.filter(booking__booking_reference="DEMO-AZIZ-Duplicate").count(), 1)

    def test_operation_waits_for_correction_commit(self):
        started = Event()

        def create():
            try:
                started.set()
                return TransportOperationSerializer(self.create_bt()).data
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                dossier = Dossier.objects.select_for_update().get(pk=self.dossier.pk)
                correct_dossier(dossier, **self.body)
                future = pool.submit(create)
                self.assertTrue(started.wait(5))
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.2)
            response = future.result(timeout=10)
        operation = TransportOperation.objects.get(pk=response["id"])
        self.assertEqual(operation.booking_container.booking.booking_reference, self.body["booking_reference"])
        self.assertEqual(response["booking_reference"], self.body["booking_reference"])
        self.assertEqual(operation.booking_container.booking.dossier.dossier_reference, self.body["dossier_reference"])
        self.assertEqual(BookingContainer.objects.get(pk=self.links[1].pk).seal_number, "")
