from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase

from accounts.testing import force_session
from core.roles import DATA_ENTRY, DISPATCHER, FLEET_MANAGER, PLANNER
from customers.models import Customer

from .models import Booking, BookingContainer, Container, ContainerMovement, Dossier
from .services import change_container_status


class EntryApiTests(TestCase):
    complete = "/api/v1/dossiers/complete/"
    resources = ("customers", "dossiers", "bookings", "containers", "booking-containers")

    def login(self, role):
        user = get_user_model().objects.create_user(
            username=f"DEMO-AZIZ-{role}", email=f"DEMO-AZIZ-{role}@example.test",
            is_superuser=role == "admin",
        )
        if role != "admin":
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)

    def send(self, method, path, data, expected):
        response = getattr(self.client, method)(path, data=data, content_type="application/json")
        self.assertEqual(response.status_code, expected, (method, path, response.content[:400]))
        return response.json() if response.content else None

    def create(self, key, **fields):
        return self.send("post", f"/api/v1/{key}/", fields, 201)["id"]

    def sheet(self):
        return {
            "customer": {"name": "DEMO-AZIZ-Client", "code": "DEMO-AZIZ-C"},
            "dossier_reference": "DEMO-AZIZ-D",
            "booking_reference": "DEMO-AZIZ-B",
            "containers": [
                {"container": {"container_number": "DEMO-AZIZ-N1"}, "seal_number": "DEMO-AZIZ-S"},
                {"container": {"container_number": "DEMO-AZIZ-N2"}},
            ],
        }

    def transport(self):
        return dict(flow="EXPORT", total_price="750.125", contact_phone="71000000",
                    customer_location="DEMO-AZIZ-Tunis", vessel_at="2027-01-12T10:00",
                    vessel_name="DEMO-AZIZ-Navire", expected_quantity=6, container_type="40 HC",
                    shipping_line="DEMO-AZIZ-Line")

    def test_export_before_numbers(self):
        self.login(DATA_ENTRY)
        note = "DEMO-AZIZ-Conteneurs propres pour produits alimentaires"
        payload = dict(self.sheet(), containers=[], transport=dict(self.transport(), customer_instructions=note))
        result = self.send("post", self.complete, payload, 201)
        self.assertEqual(result["booking_containers"], [])
        details = result["dossier"]["transport"]
        self.assertEqual(details["next_step"], "COORDINATION")
        self.assertEqual(details["shipping_line"], "DEMO-AZIZ-Line")
        self.assertEqual(details["customer_instructions"], note)
        self.assertEqual(details["expected_quantity"], 6)
        self.assertEqual(details["total_price"], "750.125")
        self.assertEqual(details["vessel_at"], "2027-01-12T10:00:00+01:00")
        url = f"/api/v1/dossiers/{result['dossier']['id']}/"
        self.assertEqual(self.client.get(url).json()["transport"], details)
        self.login(PLANNER)
        public = self.client.get(url).json()["transport"]
        self.assertNotIn("total_price", public)
        self.assertNotIn("contact_phone", public)

    def test_export_requires_carrier_but_not_instructions(self):
        self.login(DATA_ENTRY)
        transport = self.transport()
        del transport["shipping_line"]
        payload = dict(self.sheet(), containers=[], transport=transport)
        error = self.send("post", self.complete, payload, 400)
        self.assertIn("shipping_line", error["transport"])
        transport["shipping_line"] = " DEMO-AZIZ-Autre compagnie "
        result = self.send("post", self.complete, payload, 201)["dossier"]["transport"]
        self.assertEqual(result["shipping_line"], "DEMO-AZIZ-Autre compagnie")
        self.assertEqual(result["customer_instructions"], "")

    def test_import_number_and_return_required(self):
        self.login(DATA_ENTRY)
        details = self.transport()
        for key in ("expected_quantity", "container_type", "vessel_name"):
            del details[key]
        details.update(flow="IMPORT", shipping_line="DEMO-AZIZ-Line")
        payload = dict(self.sheet(), transport=details)
        self.send("post", self.complete, payload, 400)
        details["empty_return_location"] = "DEMO-AZIZ-Parc"
        self.send("post", self.complete, dict(payload, transport=dict(
            details, customer_instructions="DEMO-AZIZ-Export")), 400)
        self.send("post", self.complete, dict(payload, containers=[]), 400)
        result = self.send("post", self.complete, payload, 201)
        self.assertEqual(result["dossier"]["transport"]["expected_quantity"], 2)
        self.assertEqual(result["dossier"]["transport"]["next_step"], "PLANNING")
        self.assertEqual(result["dossier"]["transport"]["total_price"], "750.125")

    def test_invalid_transport_is_atomic(self):
        self.login(DATA_ENTRY)
        self.send("post", self.complete, dict(self.sheet(), transport=self.transport()), 400)
        for bad in (dict(flow="OTHER"), dict(total_price="-1"), dict(total_price="1.0001"),
                    dict(shipping_line="  "), dict(shipping_line="DEMO-AZIZ-" + "x" * 100),
                    dict(customer_instructions="DEMO-AZIZ-" + "x" * 1000),
                    dict(empty_return_location="DEMO-AZIZ-Parc"), dict(expected_quantity=0), dict(contact_phone="")):
            self.send("post", self.complete, dict(self.sheet(), containers=[],
                                                 transport={**self.transport(), **bad}), 400)
        self.assertFalse(Customer.objects.exists())

    def test_write_permissions(self):
        for role in (None, PLANNER, DISPATCHER, FLEET_MANAGER, DATA_ENTRY):
            if role:
                self.login(role)
            for resource in self.resources:
                url = f"/api/v1/{resource}/"
                self.send("delete", url + "1/", {}, 403)
                if role != DATA_ENTRY:
                    self.send("post", url, {}, 403)
                    self.send("put", url + "1/", {}, 403)
            if role != DATA_ENTRY:
                self.send("post", self.complete, self.sheet(), 403)
        self.assertFalse(Customer.objects.exists())

    def test_csrf(self):
        self.client = Client(enforce_csrf_checks=True)
        self.login("admin")
        for key in self.resources:
            url = f"/api/v1/{key}/"
            self.send("post", url, {}, 403)
            self.send("put", url + "1/", {}, 403)
            self.send("delete", url + "1/", {}, 403)
        self.send("post", self.complete, self.sheet(), 403)
        token = self.client.get("/api/v1/auth/csrf/").json()["csrfToken"]
        response = self.client.post(self.complete, self.sheet(), content_type="application/json",
                                    HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201)

    def test_crud_and_protected_deletes(self):
        self.login(DATA_ENTRY)
        client = self.create("customers", name="DEMO-AZIZ-C", code="")
        dossier = self.create("dossiers", customer=client, dossier_reference="DEMO-AZIZ-D")
        booking = self.create("bookings", dossier=dossier, booking_reference="DEMO-AZIZ-B")
        number = self.create("containers", container_number="DEMO-AZIZ-N")
        link = self.create("booking-containers", booking=booking, container=number)
        edits = (
            (f"customers/{client}/", {"name": "DEMO-AZIZ-C2", "phone": "123"}),
            (f"dossiers/{dossier}/", {"dossier_reference": "DEMO-AZIZ-D2", "customer": client}),
            (f"bookings/{booking}/", {"booking_reference": "DEMO-AZIZ-B2", "dossier": dossier}),
            (f"containers/{number}/", {"container_number": "DEMO-AZIZ-N2", "container_type": "40HC"}),
            (f"booking-containers/{link}/", {"booking": booking, "container": number, "seal_number": "DEMO-AZIZ-S"}),
        )
        for path, values in edits:
            url = "/api/v1/" + path
            result = self.send("put", url, values, 200)
            self.assertEqual(result, self.client.get(url).json())
            self.assertTrue(values.items() <= result.items())
            self.send("put", url, {**values, "created_at": "2026-01-01"}, 400)
            self.send("patch", url, values, 405)
            self.send("delete", url, {}, 403)
        self.assertIsNone(Customer.objects.get(pk=client).code)
        self.login("admin")
        for path, _ in edits[:-1]:
            self.send("delete", "/api/v1/" + path, {}, 400)
        for path, _ in reversed(edits):
            url = "/api/v1/" + path
            self.send("delete", url, {}, 204)
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_complete_and_reuse(self):
        self.login(DATA_ENTRY)
        result = self.send("post", self.complete, self.sheet(), 201)
        self.assertEqual(result["booking"]["customer"], result["customer"]["id"])
        self.assertEqual(result["booking"]["dossier"], result["dossier"]["id"])
        first, second = result["booking_containers"]
        self.assertEqual(first["seal_number"], "DEMO-AZIZ-S")
        self.assertEqual(second["booking"], result["booking"]["id"])
        self.send("post", self.complete, {
            "customer_id": result["customer"]["id"], "dossier_reference": "DEMO-AZIZ-D2",
            "booking_reference": "DEMO-AZIZ-B2", "containers": [{"container_id": first["container"]}],
        }, 201)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Container.objects.count(), 2)
        self.assertEqual(BookingContainer.objects.count(), 3)
        self.assertFalse(ContainerMovement.objects.exists())

    def test_last_line_failure_rolls_back_every_record(self):
        self.login(DATA_ENTRY)
        data = self.sheet()
        data["containers"][1] = data["containers"][0]
        errors = self.send("post", self.complete, data, 400)
        self.assertIn("containers.1", errors)
        for model in (Customer, Dossier, Booking, Container, BookingContainer):
            self.assertFalse(model.objects.exists())

    def test_invalid_payloads(self):
        self.login(DATA_ENTRY)
        for fields in ({"containers": []}, {"customer_id": True}, {"containers": [{}]},
                       {"containers": [{"container": {"container_number": "DEMO-AZIZ", "status": "LOADED"}}]},
                       {"customer": {"name": "DEMO-AZIZ", "email": "invalid"}}, {"unexpected": 1}):
            self.send("post", self.complete, {**self.sheet(), **fields}, 400)
        self.assertFalse(Customer.objects.exists())
        self.send("post", "/api/v1/dossiers/", {"customer": 999999, "dossier_reference": "DEMO-AZIZ"}, 400)

    def test_duplicates_and_reassignment(self):
        self.login(DATA_ENTRY)
        result = self.send("post", self.complete, self.sheet(), 201)
        link = result["booking_containers"][0]
        for resource, fields in (
            ("customers", self.sheet()["customer"]),
            ("dossiers", {"customer": result["customer"]["id"], "dossier_reference": "DEMO-AZIZ-D"}),
            ("bookings", {"dossier": result["dossier"]["id"], "booking_reference": "DEMO-AZIZ-B2"}),
            ("containers", {"container_number": link["container_number"]}),
            ("booking-containers", {"booking": link["booking"], "container": link["container"]}),
        ):
            self.send("post", f"/api/v1/{resource}/", fields, 400)
        another = self.create("containers", container_number="DEMO-AZIZ-N3")
        self.send("put", f"/api/v1/booking-containers/{link['id']}/",
                  {"booking": link["booking"], "container": another}, 400)
        self.assertEqual(BookingContainer.objects.get(pk=link["id"]).container_id, link["container"])

    def test_status_and_movement_are_protected(self):
        self.login("admin")
        pk = self.create("containers", container_number="DEMO-AZIZ-N")
        url = f"/api/v1/containers/{pk}/"
        change_container_status(container_id=pk, new_status=Container.Status.OUT_FOR_LOADING)
        fields = {"container_number": "DEMO-AZIZ-N2"}
        self.send("put", url, {**fields, "status": "LOADED"}, 400)
        self.send("put", url, {**fields, "status_updated_at": None}, 400)
        self.assertEqual(self.send("put", url, fields, 200)["status"], "OUT_FOR_LOADING")
        self.send("delete", url, {}, 400)
        self.send("post", "/api/v1/container-movements/", {}, 405)
        self.assertEqual(ContainerMovement.objects.count(), 1)

    def test_mixed_reuse_rejects_ambiguous_or_repeated_references(self):
        self.login(DATA_ENTRY)
        client = self.create("customers", name="DEMO-AZIZ-existing")
        number = self.create("containers", container_number="DEMO-AZIZ-existing")
        sheet = self.sheet()
        self.send("post", self.complete, {**sheet, "customer_id": client}, 400)
        sheet["containers"][0]["container_id"] = number
        self.send("post", self.complete, sheet, 400)
        sheet["containers"] = [{"container_id": number}, {"container_id": number}]
        self.send("post", self.complete, sheet, 400)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertFalse(Booking.objects.exists())
        sheet["containers"][1] = {"container": {"container_number": "DEMO-AZIZ-new"}}
        self.send("post", self.complete, sheet, 201)
        self.assertEqual(Container.objects.count(), 2)

    def test_put_rolls_back_duplicate_and_resets_omitted_optional_fields(self):
        self.login(DATA_ENTRY)
        first = self.create("customers", name="DEMO-AZIZ-A", code="DEMO-AZIZ-A", phone="123")
        self.create("customers", name="DEMO-AZIZ-B", code="DEMO-AZIZ-B")
        url = f"/api/v1/customers/{first}/"
        errors = self.send("put", url, {"name": "DEMO-AZIZ-C", "code": "DEMO-AZIZ-B"}, 400)
        self.assertIn("code", errors)
        self.assertEqual(Customer.objects.get(pk=first).name, "DEMO-AZIZ-A")
        result = self.send("put", url, {"name": "DEMO-AZIZ-C"}, 200)
        self.assertIsNone(result["code"])
        self.assertEqual(result["phone"], "")
