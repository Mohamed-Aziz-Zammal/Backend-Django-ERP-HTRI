from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from accounts.testing import force_session
from core.roles import COORDINATOR, DATA_ENTRY, DISPATCHER, PLANNER
from customers.models import Customer
from logistics.models import Booking, Container, Dossier, DossierTransport
from .models import TransportOperation


class CoordinationTests(TestCase):
    queue = "/api/v1/export-bookings/"
    agenda = "/api/v1/export-planning/"

    def setUp(self):
        client = Customer.objects.create(name="DEMO-AZIZ-Client")
        for flow in ("IMPORT", "EXPORT"):
            dossier = Dossier.objects.create(customer=client, dossier_reference="DEMO-AZIZ-" + flow)
            DossierTransport.objects.create(dossier=dossier, flow=flow, total_price="120.000",
                contact_phone="71000000", customer_location="DEMO-AZIZ-Tunis", vessel_at=timezone.now(),
                expected_quantity=6, container_type="40 HC")
            booking = Booking.objects.create(dossier=dossier, booking_reference="DEMO-AZIZ-B" + flow)
            if flow == "IMPORT":
                self.inbound = f"{self.queue}{booking.pk}/"
        self.detail = f"{self.queue}{booking.pk}/"
        self.url = self.detail + "appointments/"
        self.body = dict(container_numbers=["DEMO-AZIZ-N1", "DEMO-AZIZ-N2"], requested_at="2027-02-03T08:00")

    def login(self, role):
        user = get_user_model().objects.create_user(username="DEMO-AZIZ-" + role,
                                                    email=f"demo-aziz-{role}@example.test")
        user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def post(self, status=200, **changes):
        response = self.client.post(self.url, {**self.body, **changes}, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:500])
        return response.json()

    def test_roles(self):
        for role in (None, DATA_ENTRY, DISPATCHER):
            if role:
                self.login(role)
            for path in (self.queue, self.detail, self.agenda):
                self.assertEqual(self.client.get(path).status_code, 403)
            self.post(403)
        self.login(PLANNER)
        self.post(403)
        self.assertEqual(self.client.get(self.queue).status_code, 403)
        self.assertEqual(self.client.get(self.agenda).status_code, 200)
        self.login(COORDINATOR)
        self.assertEqual(self.client.get(self.agenda).status_code, 403)
        self.assertEqual(self.client.get(self.inbound).status_code, 404)
        self.assertEqual(self.client.post(self.inbound + "appointments/", self.body,
                                         content_type="application/json").status_code, 404)

    def test_partial_batches_and_planner(self):
        self.login(COORDINATOR)
        listing = self.client.get(self.queue).json()
        self.assertEqual(listing["count"], 1)
        self.assertNotIn("total_price", listing["results"][0])
        self.assertEqual(listing["results"][0]["remaining"], 6)
        Container.objects.create(container_number="DEMO-AZIZ-N1", container_type="40 HC")
        first = self.post()
        self.assertEqual(first["remaining"], 4)
        self.assertEqual(first["trips"], self.post()["trips"])
        for n in (3, 5):
            result = self.post(container_numbers=[f"DEMO-AZIZ-N{n}", f"DEMO-AZIZ-N{n+1}"],
                               requested_at=f"2027-02-0{n+1}T08:00")
            self.assertEqual(result["remaining"], 5-n)
        self.post(400, container_numbers=["DEMO-AZIZ-N7"])
        self.assertEqual(Container.objects.count(), 6)
        self.assertEqual(self.client.get(self.detail).json()["scheduled"], 6)
        self.login(PLANNER)
        trips = self.client.get(self.agenda).json()
        self.assertEqual(trips["count"], 6)
        self.assertEqual(trips["results"][0]["customer_requested_at"], "2027-02-03T08:00:00+01:00")
        self.assertEqual(self.client.get("/api/v1/operations/").json()["count"], 6)
        self.login(DISPATCHER)
        self.assertEqual(self.client.get("/api/v1/operations/").json()["count"], 0)

    def test_reschedule_and_rollback(self):
        self.login(COORDINATOR)
        first = self.post()["trips"][0]
        changed = dict(container_numbers=[first["container_number"]], requested_at="2027-02-03T12:00")
        self.post(400, **changed)
        self.post(original_at=first["customer_requested_at"], **changed)
        self.post(400, original_at=first["customer_requested_at"], requested_at="2027-02-03T16:00",
                  container_numbers=changed["container_numbers"])
        trip = TransportOperation.objects.get(pk=first["id"])
        self.assertEqual(trip.bt_number, first["bt_number"])
        self.assertEqual(trip.history.count(), 2)
        self.assertEqual(timezone.localtime(trip.customer_requested_at).hour, 12)
        self.post(400, container_numbers=["DEMO-AZIZ-N3", "demo-aziz-n3"])
        self.post(400, container_numbers=[f"DEMO-AZIZ-N{i}" for i in range(3, 8)])
        self.assertEqual(Container.objects.count(), 2)
        self.assertEqual(TransportOperation.objects.count(), 2)
