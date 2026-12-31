from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER

from .models import Driver, Trailer, Vehicle


class FleetReadApiTests(TestCase):
    @staticmethod
    def create_resources(number):
        prefix = f"DEMO-AZIZ-{number:02d}"
        return {
            "vehicle": Vehicle.objects.create(
                registration_number=f"{prefix}-V", vehicle_type="Tracteur"
            ),
            "trailer": Trailer.objects.create(registration_number=f"{prefix}-T"),
            "driver": Driver.objects.create(full_name=f"{prefix}-Chauffeur"),
        }

    @classmethod
    def setUpTestData(cls):
        cls.resources = cls.create_resources(10)

    def login(self, role=None, superuser=False):
        user = get_user_model().objects.create_user(
            email=f"DEMO-AZIZ-fleet-{'admin' if superuser else role or 'user'}@example.test",
            username=f"DEMO-AZIZ-{role or 'user'}", is_superuser=superuser
        )
        if role:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def assert_access(self, status):
        for name, obj in self.resources.items():
            url = f"/api/v1/{name}s/"
            with self.subTest(resource=name, action="list"):
                self.assertEqual(reverse(f"{name}-list"), url)
                self.assertEqual(self.client.get(url).status_code, status)
            with self.subTest(resource=name, action="detail"):
                detail = f"{url}{obj.pk}/"
                self.assertEqual(reverse(f"{name}-detail", args=[obj.pk]), detail)
                self.assertEqual(self.client.get(detail).status_code, status)

    def test_anonymous_is_rejected(self):
        self.assert_access(403)

    def test_directory_requires_dispatcher(self):
        path = "/api/v1/dispatch-drivers/"
        for role in (None, FLEET_MANAGER, PLANNER, DATA_ENTRY):
            if role:
                self.login(role)
            self.assertEqual(self.client.get(path).status_code, 403)
            for suffix in ("", "1/archive/", "1/reactivate/"):
                self.assertEqual(self.client.post(path + suffix, {}, content_type="application/json").status_code, 403)

    def test_driver_directory_and_reactivation(self):
        self.login(DISPATCHER)
        path = "/api/v1/dispatch-drivers/"

        def post(suffix, body, code):
            response = self.client.post(path + suffix, body, content_type="application/json")
            self.assertEqual(response.status_code, code, response.content[:400])
            return response

        payload = dict(full_name=" DEMO-AZIZ-New ", phone="71000000")
        post("", dict(payload, is_active=False), 400)
        post("", {"full_name": " "}, 400)
        pk = post("", payload, 201).json()["id"]
        post("", payload, 400)
        result = self.client.get(path, {"search": "71000000"}).json()["results"]
        self.assertEqual(result[0]["full_name"], "DEMO-AZIZ-New")
        self.assertFalse(result[0]["reserved"])
        post(f"{pk}/archive/", {}, 204)
        self.assertEqual(self.client.get(path, {"search": "New"}).json()["count"], 0)
        self.assertEqual(self.client.get(path, {"archived": 1}).json()["results"][0]["id"], pk)
        post("", payload, 400)
        post(f"{pk}/reactivate/", {}, 204)
        self.assertTrue(Driver.objects.get(pk=pk).is_active)
        self.assertEqual(self.client.delete(path + str(pk) + "/archive/").status_code, 405)

    def test_user_without_role_is_rejected(self):
        self.login()
        self.assert_access(403)

    def test_other_roles_are_rejected(self):
        for role in (DATA_ENTRY, PLANNER):
            with self.subTest(role=role):
                self.login(role)
                self.assert_access(403)

    def test_allowed_roles_can_read(self):
        for role in (DISPATCHER, FLEET_MANAGER):
            with self.subTest(role=role):
                self.login(role)
                self.assert_access(200)

    def test_superuser_can_read(self):
        self.login(superuser=True)
        self.assert_access(200)

    def test_detail_fields(self):
        self.login(DISPATCHER)
        vehicle = self.resources["vehicle"]
        trailer = self.resources["trailer"]
        driver = self.resources["driver"]
        expected = {
            "vehicle": {
                "id": vehicle.pk,
                "registration_number": vehicle.registration_number,
                "vehicle_type": vehicle.vehicle_type,
                "axle_count": None,
            },
            "trailer": {
                "id": trailer.pk,
                "registration_number": trailer.registration_number,
                "trailer_type": trailer.trailer_type,
                "axle_count_min": trailer.axle_count_min,
                "axle_count_max": trailer.axle_count_max,
                "planned_tires_min": trailer.planned_tires_min,
                "planned_tires_max": trailer.planned_tires_max,
                "created_at": timezone.localtime(trailer.created_at).isoformat(),
            },
            "driver": {"id": driver.pk, "full_name": driver.full_name, "phone": ""},
        }
        for name, body in expected.items():
            with self.subTest(resource=name):
                url = reverse(f"{name}-detail", args=[body["id"]])
                self.assertEqual(self.client.get(url).json(), body)

    def test_post_is_rejected(self):
        self.login(FLEET_MANAGER)
        for name, obj in self.resources.items():
            with self.subTest(resource=name):
                response = self.client.post(reverse(f"{name}-list"), {})
                self.assertEqual(response.status_code, 405)
                self.assertEqual(type(obj).objects.count(), 1)

    def test_list_ordering(self):
        self.login(DISPATCHER)
        earlier = self.create_resources(1)
        duplicate = Driver.objects.create(full_name=earlier["driver"].full_name)
        for name, obj in self.resources.items():
            with self.subTest(resource=name):
                expected = [earlier[name].pk, obj.pk]
                if name == "driver":
                    expected.insert(1, duplicate.pk)
                rows = self.client.get(reverse(f"{name}-list")).json()["results"]
                self.assertEqual([row["id"] for row in rows], expected)

    def test_list_query_counts_are_constant(self):
        self.login(FLEET_MANAGER)
        for size in (1, 10):
            if size == 10:
                for number in range(1, 10):
                    self.create_resources(number)
            for name in self.resources:
                with self.subTest(resource=name, rows=size):
                    url = reverse(f"{name}-list")
                    # Session, user, role check, pagination count and page rows.
                    with self.assertNumQueries(6):  # Includes one session authority lookup.
                        response = self.client.get(url)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(len(response.json()["results"]), size)
