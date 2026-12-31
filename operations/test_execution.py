from datetime import timedelta
from uuid import uuid4

from django.test import TestCase
from django.utils import timezone

from core.roles import COORDINATOR, DATA_ENTRY, DISPATCHER, PLANNER
from fleet.models import Driver, Trailer, Vehicle
from maintenance.models import MaintenanceIntervention
from .models import DispatchItem, DriverBonus, TransportOperation
from .test_planning import PlanningFixture


class ExecutionTests(PlanningFixture, TestCase):
    root = "/api/v1/dispatch/"

    def setUp(self):
        super().setUp()
        self.driver = Driver.objects.create(full_name="DEMO-AZIZ-First")
        self.second = Driver.objects.create(full_name="DEMO-AZIZ-Second")
        self.truck = Vehicle.objects.create(registration_number="DEMO-AZIZ-V", vehicle_type="Test")
        self.trailer = Trailer.objects.create(registration_number="DEMO-AZIZ-T")
        self.start = self.at - timedelta(minutes=15)
        self.end = self.at + timedelta(hours=4)
        self.slot = dict(start=self.start.isoformat(), end=self.end.isoformat())

    def release(self, links, route="DIRECT"):
        self.login(PLANNER)
        plan = self.plan(links, route=route)
        for index in range(len(links)):
            self.approve(plan, index)
        self.login(DISPATCHER)
        self.pk = plan["items"][0]["item_id"]

    def send(self, action, status=204, **body):
        response = self.client.post(f"{self.root}{self.pk}/{action}/", body, content_type="application/json")
        self.assertEqual(response.status_code, status, response.content[:400])

    def detail(self):
        response = self.client.get(f"{self.root}{self.pk}/")
        self.assertEqual(response.status_code, 200, response.content[:400])
        return response.json()

    def assign(self, status=204, **changes):
        data = dict(self.slot, driver=self.driver.pk, trailer=self.trailer.pk, vehicle=self.truck.pk,
                    operation_id=self.detail()["current"]["id"])
        self.send("assign", status, **{**data, **changes})

    def steps(self, *steps):
        for step in steps:
            self.send("advance", expected=step)

    def available(self):
        return self.client.get(self.root + "availability/", self.slot).json()

    def tracking(self, tab, search=""):
        self.login(PLANNER)
        response = self.client.get(self.base + "tracking/", {"tab": tab, "search": search})
        self.assertEqual(response.status_code, 200)
        self.login(DISPATCHER)
        return response.json()

    def test_tracking_group_requires_both_deliveries_even_when_searching(self):
        self.release(self.links)
        self.assign()
        steps = ("TO_DEPOT", "COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED", "TO_PORT", "DELIVERED")
        self.steps(*steps)
        board = self.tracking("active", "DEMO-AZIZ-A")
        self.assertEqual(board["counts"]["finished"], 0)
        self.assertEqual(board["count"], 1)
        items = board["results"][0]["items"]
        self.assertEqual([item["stage"] for item in items], ["DELIVERED", "ASSIGNED"])
        self.assertNotIn("total_price", items[0])
        self.pk = self.links[1].dispatch_item.pk
        self.steps(*steps)
        finished = self.tracking("finished")
        self.assertEqual(finished["count"], 1)
        self.assertEqual(finished["counts"]["active"], 0)
        self.assertTrue(all(i["ended_at"] for i in finished["results"][0]["items"]))

    def test_rights(self):
        self.pk = 1
        for role in (None, DATA_ENTRY, COORDINATOR, PLANNER):
            if role:
                self.login(role)
            for suffix in ("", "1/", "availability/", "weekly/"):
                self.assertEqual(self.client.get(self.root + suffix).status_code, 403)
            for name in ("assign", "bonus", "advance", "reroute"):
                self.send(name, 403)
            if role != PLANNER:
                self.assertEqual(self.client.get(self.root + "park/").status_code, 403)
                self.send("departure", 403)

    def test_export_park_exit_and_weekly_driver_totals(self):
        self.release(self.links[:1])
        self.assertEqual(self.client.get(self.root).json()["counts"]["waiting"], 1)
        self.send("advance", 400, expected="TO_DEPOT")
        self.assign()
        self.assign(400)
        self.steps("TO_DEPOT", "COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED")
        self.send("advance", 400, expected="LOADED")
        self.assertEqual(self.available()["trailer"]["available"], 0)
        self.send("reroute", destination="PARK")
        self.login(PLANNER)
        sent_item = self.client.get(self.base + "?sent=1").json()["results"][0]["items"][0]
        self.assertEqual((sent_item["route"], sent_item["stage"]), ("PARK", "LOADED"))
        self.login(DISPATCHER)
        self.assertEqual(self.tracking("planned")["count"], 1)
        self.steps("TO_PARK")
        self.assertEqual(self.tracking("incoming")["counts"], dict(
            active=1, finished=0, park=0, planned=0, incoming=1))
        self.steps("PARKED")
        self.assertEqual(self.tracking("park")["results"][0]["items"][0]["stage"], "PARKED")
        self.assertEqual(self.available()["trailer"]["available"], 1)
        self.assertEqual(self.available()["vehicle"]["available"], 1)
        self.assertEqual(self.available()["driver"]["available"], 2)
        first = self.detail()["current"]["id"]
        self.assertEqual(self.detail()["stage"], "PARKED")
        self.login(PLANNER)
        self.assertEqual(self.client.get(self.root + "park/").json()["count"], 1)
        exit_at = (timezone.now() + timedelta(minutes=5)).isoformat()
        self.send("departure", departure=exit_at)
        self.login(DISPATCHER)
        self.send("departure", 400, departure=exit_at)
        self.assertEqual(self.client.get(self.root + "?tab=waiting").json()["count"], 1)
        self.assertTrue(self.client.get(self.inbox).json()["results"][0]["park_exit"])
        self.assign(driver=self.second.pk, start=exit_at)
        self.assertEqual(self.detail()["stage"], "PARKED")
        self.steps("TO_PORT", "DELIVERED")
        completed = self.tracking("finished")
        self.assertEqual(completed["counts"]["park"], 0)
        self.assertEqual(completed["results"][0]["items"][0]["driver"], self.second.full_name)
        info = self.detail()
        self.assertEqual(info["previous"]["driver"], self.driver.full_name)
        self.assertEqual(info["current"]["driver"], self.second.full_name)
        self.assertEqual(self.client.get(self.root + "park/").json()["count"], 0)
        self.assertEqual(self.client.get(self.root + "?tab=finished").json()["count"], 1)
        self.assertTrue(info["events"])
        self.assertEqual(DispatchItem.objects.get(pk=self.pk).booking_container.container.status, "SHIPPED")
        bonus = dict(operation_id=first, amount="10.125", reason="DEMO-AZIZ-Extra",
                     date="2027-01-04", request_id=str(uuid4()))
        self.send("bonus", **bonus)
        self.send("bonus", **bonus)
        for day in ("2027-01-10", "2027-01-11"):
            self.send("bonus", **{**bonus, "operation_id": info["current"]["id"], "date": day, "request_id": str(uuid4())})
        self.send("bonus", 400, **{**bonus, "amount": "-5"})
        self.assertEqual(DriverBonus.objects.count(), 3)
        report = self.client.get(self.root + "weekly/?day=2027-01-09").json()
        self.assertEqual((report["start"], report["end"], report["total"]), ("2027-01-04", "2027-01-10", "20.250"))
        self.assertEqual(len(report["drivers"]), 2)

    def test_import_return_and_maintenance(self):
        self.release([self.inbound])
        intervention = MaintenanceIntervention.objects.create(
            vehicle=self.truck, intervention_date=timezone.localdate(), reference="DEMO-AZIZ-Repair",
            description="DEMO-AZIZ-Check", status="IN_PROGRESS")
        self.assertEqual(self.available()["vehicle"]["maintenance"], 1)
        self.assign(400)
        intervention.status = "COMPLETED"
        intervention.save()
        self.assign()
        self.steps("FROM_PORT", "TO_CLIENT", "AT_CLIENT", "UNLOADING", "UNLOADED")
        self.assertEqual(self.client.get(self.root).json()["counts"]["finished"], 0)
        self.steps("RETURNING", "RETURNED")
        self.assertEqual(self.tracking("finished")["results"][0]["items"][0]["stage"], "RETURNED")
        self.assertEqual(self.inbound.container.movements.count(), 2)
        self.assertEqual(self.detail()["current"]["status"], "COMPLETED")

    def test_pair_and_conflicts(self):
        self.release(self.links)
        self.assertTrue(self.detail()["grouped"])
        self.assign()
        self.assertEqual(TransportOperation.objects.filter(driver=self.driver).count(), 2)
        self.release([self.inbound])
        self.assign(400)
        self.assertEqual(self.detail()["current"]["status"], "PLANNED")
        self.assign(start=self.end.isoformat(), end=(self.end + timedelta(hours=2)).isoformat())

    def test_archived_driver_cannot_be_assigned_and_history_survives(self):
        self.release(self.links[:1])
        path = f"/api/v1/dispatch-drivers/{self.driver.pk}/"

        def change(action, code):
            result = self.client.post(path + action + "/", {}, content_type="application/json")
            self.assertEqual(result.status_code, code, result.content[:400])

        change("archive", 204)
        self.assertNotIn(self.driver.pk, [r["id"] for r in self.available()["driver"]["entries"]])
        self.assign(400)
        change("reactivate", 204)
        self.assign()
        change("archive", 400)
        self.steps("TO_DEPOT")
        change("archive", 400)
        self.steps("COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED", "TO_PORT", "DELIVERED")
        self.send("bonus", operation_id=self.detail()["current"]["id"], amount="30.000",
                  reason="DEMO-AZIZ-Extra", date="2027-01-04", request_id=str(uuid4()))
        change("archive", 204)
        self.assertEqual(self.detail()["current"]["driver"], self.driver.full_name)
        self.assertEqual(self.client.get(self.root + "weekly/?day=2027-01-04").json()["total"], "30.000")

    def test_import_via_park_and_direct_export(self):
        self.release([self.inbound], route="PARK")
        self.assign()
        self.assertEqual(self.client.get(self.root + "?tab=planned").json()["count"], 1)
        self.steps("FROM_PORT", "TO_PARK")
        self.assertEqual(self.client.get(self.root + "?tab=incoming").json()["count"], 1)
        self.steps("PARKED")
        self.assertEqual(self.client.get(self.root + "?tab=park").json()["count"], 1)
        instant = (timezone.now() + timedelta(minutes=2)).isoformat()
        self.send("departure", departure=instant)
        self.assign(start=instant)
        self.steps("TO_CLIENT", "AT_CLIENT", "UNLOADING", "UNLOADED", "RETURNING", "RETURNED")
        self.release(self.links[:1])
        self.assign()
        self.steps("TO_DEPOT", "COLLECTED", "TO_CLIENT", "AT_CLIENT", "LOADING", "LOADED", "TO_PORT", "DELIVERED")
        self.assertEqual(self.detail()["stage"], "DELIVERED")
