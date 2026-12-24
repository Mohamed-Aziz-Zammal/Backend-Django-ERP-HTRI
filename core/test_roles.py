from io import StringIO

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase

from core.roles import ALL_ROLES


class SetupRolesCommandTests(TestCase):

    def run_command(self):
        call_command("setup_roles", stdout=StringIO())

    def test_creates_all_roles(self):
        self.run_command()
        self.assertTrue(Group.objects.filter(name="fleet_manager").exists())

        self.assertEqual(
            Group.objects.filter(name__in=ALL_ROLES).count(),
            len(ALL_ROLES),
        )

    def test_is_safe_to_run_twice(self):
        self.run_command()
        self.run_command()

        self.assertEqual(
            Group.objects.filter(name__in=ALL_ROLES).count(),
            len(ALL_ROLES),
        )