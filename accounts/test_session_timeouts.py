from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

from django.db import OperationalError, connection
from django.test import SimpleTestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from . import session_services as services
from .models import AccountSessionState, User
from .session_services import SessionStatus, evaluate_session_expiration
from .test_migrations import verify_test_database


START = datetime(2026, 1, 1, 8, tzinfo=UTC)
ABSOLUTE = START + timedelta(hours=8)
IDLE = START + timedelta(minutes=30)
TICK = timedelta(microseconds=1)


class ExpirationTests(SimpleTestCase):
    # SimpleTestCase forbids database access for every pure evaluation.
    def test_exact_boundaries_and_precedence(self):
        late = ABSOLUTE - timedelta(minutes=1)
        for activity, deadline, expired in (
            (START, IDLE, SessionStatus.INACTIVITY_EXPIRED),
            (late, ABSOLUTE, SessionStatus.ABSOLUTE_EXPIRED),
            (ABSOLUTE - timedelta(minutes=30), ABSOLUTE, SessionStatus.ABSOLUTE_EXPIRED),
        ):
            for delta in (-TICK, timedelta(0), TICK):
                with self.subTest(activity=activity, delta=delta):
                    result = evaluate_session_expiration(
                        authenticated_at=START, last_activity_at=activity, now=deadline + delta,
                    )
                    self.assertEqual(result.status, SessionStatus.VALID if delta < timedelta(0) else expired)
                    self.assertEqual(result.absolute_deadline, ABSOLUTE)
                    self.assertEqual(result.inactivity_deadline, activity + timedelta(minutes=30))
                    self.assertEqual(result.effective_deadline, deadline)
        result = evaluate_session_expiration(authenticated_at=START, last_activity_at=START, now=ABSOLUTE)
        self.assertEqual(result.status, SessionStatus.ABSOLUTE_EXPIRED)

    def test_offsets_representing_the_same_instant(self):
        result = evaluate_session_expiration(
            authenticated_at=START.astimezone(timezone(timedelta(hours=1))),
            last_activity_at=START.astimezone(timezone(timedelta(hours=-5))),
            now=IDLE - TICK,
        )
        self.assertTrue(result.is_valid)
        self.assertEqual(result.effective_deadline, IDLE)

    def test_invalid_dates_and_overflow(self):
        valid = dict(authenticated_at=START, last_activity_at=START, now=START)
        for key in valid:
            for value in (None, "08:00", 0, START.replace(tzinfo=None)):
                with self.subTest(key=key, value=value):
                    result = evaluate_session_expiration(**{**valid, key: value})
                    self.assertEqual(result.status, SessionStatus.INVALID_METADATA)
                    self.assertIsNone(result.effective_deadline)
        maximum = datetime.max.replace(tzinfo=UTC)
        for start, activity, now in (
            (START, START - TICK, START), (START, START + TICK, START),
            (START + TICK, START + TICK, START), (maximum, maximum, maximum),
        ):
            result = evaluate_session_expiration(authenticated_at=start, last_activity_at=activity, now=now)
            self.assertEqual(result.status, SessionStatus.INVALID_METADATA)


class ActivityTests(TransactionTestCase):
    def setUp(self):
        verify_test_database()
        user = User.objects.create_user("DEMO-AZIZ-clock", "demo-aziz-clock@example.test")
        self.state = AccountSessionState.objects.create(
            user=user, authenticated_at=START, last_activity_at=START,
        )
        self.metadata = dict(user_id=user.pk, generation=self.state.generation)

    def record(self, now):
        with patch.object(services, "_database_now", return_value=now):
            return services.record_session_activity(**self.metadata)

    def test_rapid_activity_preserves_full_timeout_and_initial_identity(self):
        for elapsed in (TICK, timedelta(seconds=1), timedelta(seconds=59), timedelta(minutes=30)):
            now = START + elapsed
            result = self.record(now)
            self.assertTrue(result.is_valid)
            self.assertEqual(result.effective_deadline, now + timedelta(minutes=30))
            self.state.refresh_from_db()
            self.assertEqual(self.state.last_activity_at, now)
            self.assertEqual(self.state.authenticated_at, START)
            self.assertTrue(self.state.generation == self.metadata["generation"])

    def test_rejected_activity_and_equal_instants_do_not_write(self):
        for now, status in (
            (START, SessionStatus.VALID), (START - TICK, SessionStatus.INVALID_METADATA),
            (IDLE, SessionStatus.INACTIVITY_EXPIRED), (IDLE + TICK, SessionStatus.INACTIVITY_EXPIRED),
            (ABSOLUTE, SessionStatus.ABSOLUTE_EXPIRED),
        ):
            with self.subTest(now=now), CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.record(now).status, status)
            self.assertFalse(any(q["sql"].startswith(("UPDATE", "INSERT", "DELETE")) for q in queries))
        self.state.refresh_from_db()
        self.assertEqual(self.state.last_activity_at, START)
        self.assertTrue(services.revoke_session_if_current(**self.metadata))

    def test_stale_activity_cannot_refresh_replacement(self):
        self.state.generation = uuid4()
        self.state.save(update_fields=["generation"])
        before = AccountSessionState.objects.values().get()
        self.assertEqual(self.record(IDLE - TICK).status, SessionStatus.GENERATION_MISMATCH)
        self.assertTrue(AccountSessionState.objects.values().get() == before)

    def test_activity_near_absolute_limit_never_extends_it(self):
        self.state.last_activity_at = ABSOLUTE - timedelta(minutes=1)
        self.state.save(update_fields=["last_activity_at"])
        result = self.record(ABSOLUTE - TICK)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.effective_deadline, ABSOLUTE)
        self.assertEqual(self.record(ABSOLUTE).status, SessionStatus.ABSOLUTE_EXPIRED)
        self.state.refresh_from_db()
        self.assertEqual(self.state.last_activity_at, ABSOLUTE - TICK)

    def test_validation_reads_database_time_once_and_does_not_renew(self):
        now = services._database_now()
        self.state.authenticated_at = now - timedelta(hours=1)
        self.state.last_activity_at = now - timedelta(minutes=31)
        self.state.save()
        before = AccountSessionState.objects.values().get()
        for _ in range(2):
            with self.assertNumQueries(1) as queries:
                result = services.validate_session_authority(**self.metadata)
            self.assertIn("clock_timestamp()", queries.captured_queries[0]["sql"])
            self.assertEqual(result.status, SessionStatus.INACTIVITY_EXPIRED)
        self.assertTrue(AccountSessionState.objects.values().get() == before)

    def test_clock_statement_follows_both_locking_reads(self):
        now = services._database_now()
        self.state.authenticated_at = self.state.last_activity_at = now - timedelta(minutes=1)
        self.state.save()
        with CaptureQueriesContext(connection) as queries:
            result = services.record_session_activity(**self.metadata)
        self.assertTrue(result.is_valid)
        reads = [q["sql"].upper() for q in queries if q["sql"].startswith("SELECT")]
        self.assertEqual(len(reads), 3)
        self.assertIn("ACCOUNTS_USER", reads[0])
        self.assertIn("ACCOUNTS_ACCOUNT_SESSION_STATE", reads[1])
        for statement in reads[:2]:
            self.assertIn("FOR UPDATE", statement)
        self.assertIn("CLOCK_TIMESTAMP()", reads[2])
        self.state.refresh_from_db()
        self.assertGreaterEqual(self.state.last_activity_at, now)

    def test_database_errors_propagate(self):
        with patch.object(services, "_database_now", side_effect=OperationalError):
            with self.assertRaises(OperationalError):
                services.record_session_activity(**self.metadata)
        self.state.refresh_from_db()
        self.assertEqual(self.state.last_activity_at, START)
