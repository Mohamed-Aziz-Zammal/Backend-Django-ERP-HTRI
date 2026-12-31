from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from core.roles import COORDINATOR, DATA_ENTRY, DIRECTOR, DISPATCHER, PLANNER
from fleet.models import Driver, Trailer, Vehicle
from logistics.models import BookingContainer, DossierTransport
from .execution import advance, assign, schedule_exit
from .test_planning import PlanningFixture


class MonitoringTests(PlanningFixture, TestCase):
    url = "/api/v1/dossier-monitoring/"

    def setUp(self):
        super().setUp()
        director = get_user_model().objects.create_user(username="DEMO-AZIZ-Direction",
                                                         email="demo-aziz-direction@example.test")
        director.groups.add(Group.objects.get_or_create(name=DIRECTOR)[0])
        self.users[DIRECTOR] = director
        self.outbound = self.links[0].booking.dossier
        self.export = f"{self.url}{self.outbound.pk}/"
        self.incoming = f"{self.url}{self.inbound.booking.dossier_id}/"
        self.operator = self.users[DISPATCHER]
        self.resources = dict(driver=Driver.objects.create(full_name="DEMO-AZIZ-Driver"),
                              vehicle=Vehicle.objects.create(registration_number="DEMO-AZIZ-TR", vehicle_type="Test"),
                              trailer=Trailer.objects.create(registration_number="DEMO-AZIZ-R"))
        DossierTransport.objects.filter(flow="IMPORT").update(expected_quantity=1)

    def read(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()

    def test_read_only_and_price_visibility(self):
        for role in (None, DATA_ENTRY, COORDINATOR, DISPATCHER):
            if role:
                self.login(role)
            for url in (self.url, self.export):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.login(PLANNER)
        self.assertNotIn("total_price", self.read(self.export))
        self.assertNotIn("phone", self.read(self.url)["results"][0])
        self.login(DIRECTOR)
        self.assertEqual(self.read(self.export)["total_price"], "900.000")
        self.assertEqual(self.read("/api/v1/dispatch/weekly/?day=2027-01-04")["total"], "0.000")
        self.assertEqual(self.client.post(self.url, {}).status_code, 405)
        for path in ("/api/v1/dispatch/1/advance/", "/api/v1/planning/", "/api/v1/dispatch/1/bonus/"):
            self.assertEqual(self.client.post(path, {}).status_code, 403)

    def test_partial_and_unregistered(self):
        DossierTransport.objects.filter(flow="EXPORT").update(expected_quantity=6)
        self.login(DIRECTOR)
        page = self.read(self.url + "?flow=EXPORT&search=DEMO-AZIZ-A")
        self.assertEqual(page["count"], 1)
        self.assertEqual(page["summary"]["containers"], 6)
        self.assertEqual(page["summary"]["waiting"], 1)
        data = self.read(self.export)
        self.assertEqual(data["unregistered"], 4)
        self.assertEqual(data["remaining"], 6)
        self.assertEqual(data["distribution"], {"À planifier": 2})
        self.assertEqual(self.read(self.url + "?state=open")["count"], 2)
        self.assertEqual(self.client.get(self.url + "?flow=BAD").status_code, 400)

    def test_new_dossiers_without_numbers_and_full_totals_across_pages(self):
        from logistics.models import Booking, Dossier

        for index in range(26):
            dossier = Dossier.objects.create(customer=self.outbound.customer, dossier_reference=f"DEMO-AZIZ-NEW{index}")
            Booking.objects.create(dossier=dossier, booking_reference=f"DEMO-AZIZ-NEWB{index}")
            DossierTransport.objects.create(dossier=dossier, flow="EXPORT", total_price="120.000",
                contact_phone="71000000", customer_location="DEMO-AZIZ-Tunis",
                vessel_at=self.at - timedelta(days=1), expected_quantity=6)
        self.login(DIRECTOR)
        page = self.read(self.url + "?state=late&search=NEW&page=2")
        self.assertEqual(len(page["results"]), 1)
        self.assertEqual(page["summary"]["late"], 26)
        self.assertEqual(page["summary"]["remaining"], 156)
        self.assertEqual(page["results"][0]["unregistered"], 6)
        empty = self.read(self.url + "?search=DEMO-AZIZ-ABSENT")
        self.assertEqual(empty["summary"]["containers"], 0)

    def test_pair_waiting_for_second_approval(self):
        self.login(PLANNER)
        plan = self.plan(self.links)
        self.approve(plan)
        self.login(DIRECTOR)
        detail = self.read(self.export)
        self.assertEqual([row["stage"] for row in detail["containers"]], ["APPROVED", "VALIDATION"])
        self.assertEqual(detail["state"], "waiting")
        self.assertEqual(detail["remaining"], 2)

    def release(self, links, route):
        self.login(PLANNER)
        plan = self.plan(links, route=route)
        for index in range(len(links)):
            self.approve(plan, index)
        self.login(DIRECTOR)
        item = links[0].dispatch_item
        assign(item.pk, self.operator, operation_id=item.operation_id, start=self.at,
               end=self.at + timedelta(hours=1), **self.resources)
        return item

    def run_steps(self, item, *steps):
        for step in steps:
            advance(item.pk, self.operator, expected=step)

    def test_import_not_complete_until_empty_return(self):
        item = self.release([self.inbound], "DIRECT")
        self.run_steps(item, "FROM_PORT", "TO_CLIENT", "AT_CLIENT", "UNLOADING", "UNLOADED")
        self.assertEqual(self.read(self.incoming)["state"], "running")
        self.assertEqual(self.read(self.url + "?state=running")["count"], 1)
        self.run_steps(item, "RETURNING", "RETURNED")
        data = self.read(self.incoming)
        self.assertEqual((data["completed"], data["remaining"], data["state"]), (1, 0, "finished"))
        self.assertEqual(self.read(self.url + "?state=finished")["summary"]["open"], 1)

    def test_park_leg_not_double_counted(self):
        item = self.release(self.links[:1], "PARK")
        self.run_steps(item, "TO_DEPOT", "COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED",
                       "TO_PARK", "PARKED")
        page = self.read(self.url + "?state=park")
        self.assertEqual(page["count"], 1)
        self.assertEqual(page["results"][0]["remaining"], 2)
        departure = timezone.now() + timedelta(minutes=1)
        schedule_exit(item.pk, self.operator, departure=departure)
        item.refresh_from_db()
        assign(item.pk, self.operator, operation_id=item.park_operation_id, start=departure,
               end=departure + timedelta(hours=1), **self.resources)
        self.assertEqual(self.read(self.export)["parked"], 1)
        self.run_steps(item, "TO_PORT", "DELIVERED")
        detail = self.read(self.export)
        self.assertEqual((detail["completed"], detail["remaining"], detail["percent"]), (1, 1, "50.00"))
        self.assertEqual(len(detail["containers"][0]["trips"]), 2)
        self.assertTrue(detail["containers"][0]["events"])
        self.assertEqual(self.read(self.url + "?search=DEMO-AZIZ-B&flow=EXPORT")["summary"]["delivered"], 1)

    def test_grouped_and_reused_numbers(self):
        first = self.release(self.links, "DIRECT")
        for item in (first, self.links[1].dispatch_item):
            self.run_steps(item, "TO_DEPOT", "COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED",
                           "TO_PORT", "DELIVERED")
        self.assertEqual(self.read(self.export)["state"], "finished")
        BookingContainer.objects.create(booking=self.inbound.booking, container=self.links[0].container)
        DossierTransport.objects.filter(flow="IMPORT").update(expected_quantity=2)
        self.assertEqual(self.read(self.incoming)["completed"], 0)
        self.assertEqual(self.read(self.url + "?flow=EXPORT")["summary"]["delivered"], 2)
