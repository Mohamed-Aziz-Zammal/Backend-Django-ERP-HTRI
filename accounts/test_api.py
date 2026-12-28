from accounts.testing import force_session
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from core.roles import DISPATCHER, FLEET_MANAGER, PLANNER


class CurrentUserApiTests(TestCase):
    def setUp(self):
        self.url = reverse("current-user")
        self.assertEqual(self.url, "/api/v1/me/")

    def login(self, *roles, superuser=False):
        user = get_user_model().objects.create_user(
            email="DEMO-AZIZ-me-user@example.test",
            username="DEMO-AZIZ-user",
            first_name="DEMO-AZIZ",
            last_name="Test",
            is_superuser=superuser,
            is_staff=superuser,
        )
        for role in roles:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        force_session(self.client, user)
        return user

    def assert_profile(self, user, roles, superuser=False):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "id": user.pk,
            "username": "DEMO-AZIZ-user",
            "full_name": "DEMO-AZIZ Test",
            "is_superuser": superuser,
            "roles": roles,
        })

    def test_anonymous_is_rejected(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_user_without_role(self):
        self.assert_profile(self.login(), [])

    def test_user_with_role(self):
        self.assert_profile(self.login(FLEET_MANAGER), [FLEET_MANAGER])

    def test_superuser(self):
        self.assert_profile(self.login(superuser=True), [], superuser=True)

    def test_multiple_roles_are_sorted(self):
        self.assert_profile(self.login(PLANNER, DISPATCHER), [DISPATCHER, PLANNER])

    def test_writes_are_rejected(self):
        self.login()
        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.url)
                self.assertEqual(response.status_code, 405)
