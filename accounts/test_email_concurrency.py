from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from .models import User
from .test_migrations import verify_test_database


TARGET = "demo-aziz-race@example.test"


class EmailConcurrencyTests(TransactionTestCase):
    def run_race(self, creating):
        verify_test_database()
        untouched = User.objects.create_user("DEMO-AZIZ-control", "demo-aziz-control@example.test")
        names = ["DEMO-AZIZ-one", "DEMO-AZIZ-two"]
        if not creating:
            for name in names:
                User.objects.create_user(name, f"{name.lower()}@example.test")
        ready = Barrier(2, timeout=10)

        def compete(name, email):
            try:
                pid = verify_test_database()
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '8s'")
                        cursor.execute("SET LOCAL statement_timeout = '15s'")
                    if creating:
                        user = User(username=name)
                        user.set_unusable_password()
                    else:
                        user = User.objects.get(username=name)
                        User.objects.filter(pk=user.pk).update(last_name=name)
                    self.assertFalse(User.objects.filter(email=TARGET).exists())
                    ready.wait()
                    user.email = email
                    if creating:
                        user.save(force_insert=True)
                    else:
                        user.save(update_fields=["email"])
                return pid, name, "ok"
            except IntegrityError as error:
                diag = error.__cause__.diag
                self.assertEqual(diag.sqlstate, "23505")
                self.assertEqual(diag.table_name, "accounts_user")
                self.assertEqual(diag.constraint_name, "accounts_user_email_uniq")
                return pid, name, "duplicate"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(compete, names[0], TARGET), pool.submit(compete, names[1], f" {TARGET.upper()} ")]
            results = [future.result(timeout=35) for future in futures]
        self.assertEqual(len({pid for pid, _, _ in results}), 2)
        self.assertCountEqual([status for _, _, status in results], ["ok", "duplicate"])
        winner = User.objects.get(email=TARGET)
        loser = next(name for _, name, status in results if status == "duplicate")
        self.assertEqual(winner.username, next(name for _, name, status in results if status == "ok"))
        if creating:
            self.assertFalse(User.objects.filter(username=loser).exists())
        else:
            saved = User.objects.get(username=loser)
            self.assertEqual((saved.email, saved.last_name), (f"{loser.lower()}@example.test", ""))
            self.assertEqual(winner.last_name, winner.username)
        untouched.refresh_from_db()
        self.assertEqual(untouched.email, "demo-aziz-control@example.test")
        self.assertEqual(User.objects.count(), 2 if creating else 3)

    def test_concurrent_creations(self):
        self.run_race(creating=True)

    def test_concurrent_changes(self):
        self.run_race(creating=False)
