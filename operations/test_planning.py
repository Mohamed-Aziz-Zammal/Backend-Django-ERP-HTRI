from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from accounts.testing import force_session
from core.roles import COORDINATOR, DATA_ENTRY, DISPATCHER, PLANNER
from customers.models import Customer
from fleet.models import Driver, Vehicle
from logistics.models import Booking, BookingContainer, Container, Dossier, DossierTransport
from .coordination import save_appointments
from .models import DispatchLoad, TransportOperation
from .services import assign_resources, create_operation


class PlanningFixture:
    base = "/api/v1/planning/"
    inbox = "/api/v1/dispatch-inbox/"

    def setUp(self):
        self.users = {}
        for role in (COORDINATOR, DATA_ENTRY, DISPATCHER, PLANNER):
            user = get_user_model().objects.create_user(username="DEMO-AZIZ-" + role,
                                                        email=f"demo-aziz-{role}@example.test")
            user.groups.add(Group.objects.get_or_create(name=role)[0])
            self.users[role] = user
        customer = Customer.objects.create(name="DEMO-AZIZ-Client")
        self.at = timezone.now().replace(microsecond=0)
        for flow in ("IMPORT", "EXPORT"):
            dossier = Dossier.objects.create(customer=customer, dossier_reference="DEMO-AZIZ-" + flow)
            DossierTransport.objects.create(dossier=dossier, flow=flow, total_price="900.000",
                contact_phone="71000000", customer_location="DEMO-AZIZ-Tunis", vessel_at=self.at,
                expected_quantity=2, container_type="20 GP" if flow == "EXPORT" else "")
            booking = Booking.objects.create(dossier=dossier, booking_reference="DEMO-AZIZ-B" + flow)
            if flow == "IMPORT":
                self.inbound = BookingContainer.objects.create(booking=booking, container=Container.objects.create(
                    container_number="DEMO-AZIZ-IN", container_type="20FT"))
            else:
                save_appointments(booking.pk, self.users[COORDINATOR], ["DEMO-AZIZ-A", "DEMO-AZIZ-B"], self.at)
                self.links = list(booking.booking_containers.order_by("pk"))

    def login(self, role):
        force_session(self.client, self.users[role])

    def post(self, path, body, expected=200):
        response = self.client.post(self.base + path, body, content_type="application/json")
        self.assertEqual(response.status_code, expected, response.content[:500])
        return response.json() if response.content else None

    def plan(self, links, priority=1, route="PARK", expected=201):
        return self.post("", dict(priority=priority, route=route, selections=[
            dict(id=link.pk, appointment=self.at.isoformat()) for link in links]), expected)

    def approve(self, plan, index=0, expected=200):
        return self.post(f"{plan['id']}/approve/", {"item_id": plan["items"][index]["item_id"]}, expected)

class PlanningTests(PlanningFixture, TestCase):
    def test_permissions(self):
        for role in (None, COORDINATOR, DATA_ENTRY, DISPATCHER):
            if role:
                self.login(role)
            for path in (self.base, self.base + "candidates/", self.base + "tracking/"):
                self.assertEqual(self.client.get(path).status_code, 403)
            for path in ("", "1/priority/", "1/reset/", "1/approve/"):
                self.post(path, {}, 403)
            if role != DISPATCHER:
                self.assertEqual(self.client.get(self.inbox).status_code, 403)
        self.login(PLANNER)
        self.assertEqual(self.client.get(self.inbox).status_code, 403)

    def test_pair_release_and_joint_assignment(self):
        self.login(PLANNER)
        candidates = self.client.get(self.base + "candidates/").json()
        self.assertEqual(candidates["count"], 3)
        self.assertTrue(all(row["can_pair"] for row in candidates["results"]))
        plan = self.plan(self.links)
        self.plan(self.links, expected=400)
        self.assertEqual(self.client.get(self.base + "candidates/").json()["count"], 1)
        self.assertIsNone(self.approve(plan)["sent_at"])
        self.approve(plan, expected=400)
        self.login(DISPATCHER)
        self.assertEqual(self.client.get(self.inbox).json()["count"], 0)
        self.assertEqual(self.client.get("/api/v1/operations/").json()["count"], 0)
        self.login(PLANNER)
        self.assertIsNotNone(self.approve(plan, 1)["sent_at"])
        self.post(f"{plan['id']}/reset/", {}, 400)
        self.login(DISPATCHER)
        received = self.client.get(self.inbox).json()
        self.assertEqual(received["count"], 1)
        self.assertEqual(len(received["results"][0]["items"]), 2)
        self.assertEqual(self.client.get("/api/v1/operations/").json()["count"], 2)
        driver = Driver.objects.create(full_name="DEMO-AZIZ-Driver")
        vehicle = Vehicle.objects.create(registration_number="DEMO-AZIZ-Truck", vehicle_type="Test")
        assign_resources(TransportOperation.objects.first().pk, driver=driver, vehicle=vehicle,
                         planned_end_at=self.at + timedelta(hours=3))
        self.assertEqual(TransportOperation.objects.filter(driver=driver, vehicle=vehicle, status="ASSIGNED").count(), 2)
        self.assertEqual(self.client.get(self.inbox).json()["count"], 0)

    def test_inbound_priority_and_reset(self):
        self.login(PLANNER)
        with self.assertRaises(ValidationError):
            create_operation(booking_container=self.inbound, flow="IMPORT", operation_type="DELIVERY",
                             planned_start_at=self.at, changed_by=self.users[PLANNER])
        first = self.plan(self.links[:1], priority=3)
        inbound = self.plan([self.inbound], priority=4, route="DIRECT")
        self.post(f"{inbound['id']}/priority/", {"priority": 1})
        self.assertEqual(self.client.get(self.base).json()["results"][0]["id"], inbound["id"])
        self.assertIsNone(inbound["items"][0]["bt_number"])
        sent = self.approve(inbound)
        self.assertTrue(sent["items"][0]["bt_number"].startswith("BT-"))
        self.assertEqual(TransportOperation.objects.filter(flow="IMPORT").count(), 1)
        self.assertEqual(self.client.get(self.base + "?sent=1").json()["count"], 1)
        self.post(f"{first['id']}/reset/", {}, 204)
        self.assertEqual(self.client.get(self.base + "candidates/").json()["count"], 2)
        self.assertEqual(TransportOperation.objects.filter(flow="EXPORT").count(), 2)

    def test_invalid_and_stale_plans(self):
        self.login(PLANNER)
        self.plan(self.links, priority=0, expected=400)
        self.plan(self.links, route="UNKNOWN", expected=400)
        self.plan([self.inbound, self.links[0]], expected=400)
        self.plan(self.links + [self.inbound], expected=400)
        self.plan([self.links[0]] * 2, expected=400)
        Container.objects.filter(pk=self.links[0].container_id).update(container_type="40 HC")
        self.plan(self.links, expected=400)
        self.post("", {"route": "PARK", "priority": 1, "selections": [
            {"id": self.links[0].pk, "appointment": (self.at + timedelta(hours=2)).isoformat()}]}, 400)
        self.assertFalse(DispatchLoad.objects.exists())
        self.plan(self.links[:1])
        with self.assertRaises(ValidationError):
            save_appointments(self.links[0].booking_id, self.users[COORDINATOR],
                              ["DEMO-AZIZ-A"], self.at + timedelta(hours=1), self.at)
