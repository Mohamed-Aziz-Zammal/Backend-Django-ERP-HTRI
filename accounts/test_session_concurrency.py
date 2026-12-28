"""Qualify session authority transitions on three independent PostgreSQL connections."""

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from queue import SimpleQueue
from secrets import token_urlsafe
from threading import Barrier, Event
from time import monotonic

from django.contrib.auth.hashers import check_password, identify_hasher
from django.contrib.auth.models import Group, Permission
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.contrib.sessions.models import Session
from django.db import connection, connections, transaction
from django.test import TransactionTestCase, override_settings

from core.roles import PLANNER

from .authentication import authenticate_application_user
from .models import AccountSessionState, User
from .session_services import (
    SessionStatus,
    establish_session_authority,
    record_session_activity,
    revoke_all_user_sessions,
    revoke_session_if_current,
    validate_session_authority,
)
from .test_migrations import verify_test_database


FAST = "django.contrib.auth.hashers.MD5PasswordHasher"
EMAIL = "demo-aziz-concurrent@example.test"
USER = User._meta.db_table
STATE = AccountSessionState._meta.db_table
IDLE = timedelta(minutes=30)
LIFETIME = timedelta(hours=8)


def _query(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchone()


def _verify_connection():
    pid = verify_test_database()
    if _query("SHOW transaction_isolation")[0] != "read committed":
        raise RuntimeError("READ COMMITTED required")
    return pid


def _limits():
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '30s'")
        cursor.execute("SET LOCAL statement_timeout = '45s'")


def _phase(sql):
    """Classify the statement without storing SQL parameters or credential data."""
    words = sql.lower().replace('"', '').split()
    if words[:2] == ["update", USER]:
        return "write-user"
    if words[:1] == ["select"]:
        if "for update" in " ".join(words):
            if USER in words:
                return USER
            if STATE in words:
                return STATE
        if USER in words:
            return "read-user"
        if "clock_timestamp()" in words:
            return "clock"
    return None


def _blocking_sample(holder, contender):
    return _query(
        "SELECT clock_timestamp(), %s = ANY(pg_catalog.pg_blocking_pids(%s))",
        (holder, contender),
    )


def _wait_for_block(holder, contender, abort):
    end = monotonic() + 10
    while monotonic() < end and not abort.is_set():
        now, blocked = _blocking_sample(holder, contender)
        if blocked:
            return now
        abort.wait(0.1)
    raise AssertionError("Expected PostgreSQL blocking relationship not observed")


def _assert_disconnected(pids):
    end = monotonic() + 5
    while monotonic() < end:
        count, = _query(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid = ANY(%s)",
            (list(pids),),
        )
        if not count:
            return
        Event().wait(0.1)
    raise AssertionError("Worker connections still open")


@override_settings(PASSWORD_HASHERS=[FAST])
class SessionConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.observer = _verify_connection()
        self.assertTrue(connection.get_autocommit())
        self.assertTrue(_query(
            "SELECT EXISTS (SELECT FROM django_migrations WHERE app='accounts' "
            "AND name='0003_account_session_state') AND EXISTS (SELECT FROM pg_trigger "
            "WHERE tgrelid='accounts_user'::regclass AND tgname='accounts_user_revoke_on_deactivation' "
            "AND tgenabled='O')"
        )[0])
        self.secret, self.replacement = token_urlsafe(24), token_urlsafe(24)
        user = User.objects.create_user("DEMO-AZIZ-concurrent", EMAIL, self.secret)
        self.pk = user.pk
        user.groups.add(Group.objects.get_or_create(name=PLANNER)[0])
        user.user_permissions.add(Permission.objects.get(content_type__app_label="accounts", codename="change_user"))
        control = User.objects.create_user("DEMO-AZIZ-control", "demo-aziz-control@example.test", self.secret)
        self.control = control.pk
        self.assertIsNotNone(establish_session_authority(None, email=control.email, password=self.secret))
        self.control_before = self._account(self.control), self._state(self.control)
        self.before = self._account(self.pk)
        self.logins, self.failures = SimpleQueue(), SimpleQueue()
        for signal, events in ((user_logged_in, self.logins), (user_login_failed, self.failures)):
            def record(sender, queue=events, **kwargs):
                queue.put(True)

            signal.connect(record, weak=False)
            self.addCleanup(signal.disconnect, record)

    def _account(self, pk):
        user = User.objects.get(pk=pk)
        return (
            User.objects.values().get(pk=pk),
            set(user.groups.values_list("pk", flat=True)),
            set(user.user_permissions.values_list("pk", flat=True)),
        )

    def _state(self, pk=None):
        rows = AccountSessionState.objects.filter(pk=pk or self.pk)
        return rows.values_list("generation", "authenticated_at", "last_activity_at").first()

    def _login(self):
        return establish_session_authority(None, email=EMAIL, password=self.secret, expected_user_id=self.pk)

    def _incorrect(self):
        return establish_session_authority(None, email=EMAIL, password=self.replacement)

    def _initial(self):
        authority = self._login()
        self._current(authority)
        self.generation = authority.generation
        return authority

    def _activity(self):
        return record_session_activity(user_id=self.pk, generation=self.generation)

    def _logout(self):
        return revoke_session_if_current(user_id=self.pk, generation=self.generation)

    def _revoke(self):
        return revoke_all_user_sessions(user_id=self.pk)

    def _deactivate(self):
        return User.objects.filter(pk=self.pk).update(is_active=False)

    def _reactivate(self):
        self.assertEqual(User.objects.filter(pk=self.pk).update(is_active=True), 1)

    def _change_password(self):
        user = User.objects.get(pk=self.pk)
        user.set_password(self.replacement)
        user.save(update_fields=["password"])

    def _validate(self, generation, expected):
        # READ ONLY rejects any attempt by F2 to refresh or lock authority.
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '5s'")
            result = validate_session_authority(user_id=self.pk, generation=generation)
        self.assertEqual(result.status, expected)
        return result

    def _current(self, authority, *obsolete):
        self.assertIsNotNone(authority)
        self.assertEqual(authority.user_id, self.pk)
        self.assertEqual(authority.generation.version, 4)
        self.assertEqual(authority.authenticated_at, authority.last_activity_at)
        self.assertEqual(AccountSessionState.objects.filter(pk=self.pk).count(), 1)
        self.assertTrue(self._state() == (
            authority.generation, authority.authenticated_at, authority.last_activity_at,
        ))
        self._validate(authority.generation, SessionStatus.VALID)
        for old in obsolete:
            self.assertTrue(old.generation != authority.generation)
            self._validate(old.generation, SessionStatus.GENERATION_MISMATCH)

    def _missing(self, *authorities, inactive=False):
        self.assertIsNone(self._state())
        self.assertEqual(User.objects.get(pk=self.pk).is_active, not inactive)
        for authority in authorities:
            status = SessionStatus.ACCOUNT_INACTIVE if inactive else SessionStatus.STATE_MISSING
            self._validate(authority.generation, status)

    def _race(
        self, first, second, *, blocked_on=USER, rollback=False, pause_first_login=False,
        prepare=None, during=None, after_release=None, between=None, inactive=False, changed=False,
    ):
        """Hold A, prove B waits on A, then inspect A's resolution before allowing B to commit."""
        ready = Barrier(3, timeout=15)
        abort = Event()
        start = [Event(), Event()]
        staged = [Event(), Event()]
        release = [Event(), Event()]
        pids, results = {}, {}
        traces = [[], []]
        pending = [None, None]

        def gate(event, timeout=25):
            if not event.wait(timeout) or abort.is_set():
                raise AssertionError("Worker gate aborted or timed out")

        def unblock():
            abort.set()
            ready.abort()
            for event in start + staged + release:
                event.set()

        def worker(index, operation):
            def observe(execute, sql, params, many, context):
                phase = _phase(sql)
                pending[index] = phase
                result = execute(sql, params, many, context)
                pending[index] = None
                if phase:
                    traces[index].append(phase)
                if index == 0 and pause_first_login and phase == USER:
                    # C01 stops after the real row lock, before backend verification or INSERT.
                    staged[0].set()
                    gate(release[0])
                return result

            try:
                pids[index] = _verify_connection()
                self.assertTrue(User.objects.filter(pk=self.pk).exists())
                ready.wait()
                gate(start[index])
                with transaction.atomic():
                    _limits()
                    with connection.execute_wrapper(observe):
                        results[index] = operation()
                    if index or not pause_first_login:
                        staged[index].set()
                        gate(release[index])
                    if index == 0:
                        if after_release:
                            after_release()
                        if rollback:
                            transaction.set_rollback(True)
            except BaseException:
                unblock()
                raise
            finally:
                connections.close_all()

        errors = []
        futures = []
        pool = ThreadPoolExecutor(max_workers=2)
        try:
            for index, operation in enumerate((first, second)):
                futures.append(pool.submit(worker, index, operation))
            ready.wait()
            self.assertEqual(len({self.observer, *pids.values()}), 3)
            if prepare:
                prepare()
            initial = self._state()
            start[0].set()
            gate(staged[0], 15)
            if initial:
                self._validate(initial[0], SessionStatus.VALID)
            self.assertTrue(self._state() == initial)
            start[1].set()
            observed = _wait_for_block(pids[0], pids[1], abort)
            self.assertEqual(pending[1], blocked_on)
            if blocked_on == STATE:
                self.assertIn(STATE, traces[0])
            else:
                self.assertTrue(USER in traces[0] or "write-user" in traces[0])
            if blocked_on == STATE and second != self._logout:
                self.assertIn(USER, traces[1])
            if during:
                during(results.get(0), observed, pids[0], pids[1], abort)
            release[0].set()
            gate(staged[1], 15)
            # B cannot see A's changes until PostgreSQL has resolved the outer transaction.
            if rollback:
                self.assertTrue(self._state() == initial)
            if between:
                between(results[0], results[1])
            release[1].set()
            if wait(futures, timeout=15).not_done:
                raise TimeoutError("Worker completion timed out")
        except BaseException as exc:
            errors.append(exc)
        finally:
            unblock()
            if wait(futures, timeout=50).not_done:
                errors.append(TimeoutError("Worker shutdown exceeded database timeout"))
            pool.shutdown(wait=True, cancel_futures=True)
            for future in futures:
                try:
                    future.result()
                except BaseException as exc:
                    errors.append(exc)
            if pids:
                try:
                    _assert_disconnected(pids.values())
                except Exception as exc:
                    errors.append(exc)
        if errors:
            raise BaseExceptionGroup("Concurrent transaction qualification failed", errors)

        self.assertTrue(self.control_before == (self._account(self.control), self._state(self.control)))
        account = self._account(self.pk)
        expected = self.before[0].copy()
        expected["is_active"] = not inactive
        if changed:
            self.assertTrue(check_password(self.replacement, account[0]["password"]))
            self.assertFalse(check_password(self.secret, account[0]["password"]))
            expected["password"] = account[0]["password"]
        self.assertTrue(account == (expected, *self.before[1:]))
        self.assertTrue(self.logins.empty())
        self.assertFalse(Session.objects.exists())
        self.traces = traces
        return results[0], results[1]

    def test_first_logins_serialize_before_state_exists(self):
        # C01
        def absent(*args):
            self.assertIsNone(self._state())

        first, last = self._race(
            self._login, self._login, pause_first_login=True, during=absent,
            between=lambda a, b: self._current(a),
        )
        self._current(last, first)

    def test_replacements_follow_committed_lock_order(self):
        # C02
        old = self._initial()

        def between(first, last):
            self._current(first, old, last)

        first, last = self._race(self._login, self._login, between=between)
        self._current(last, old, first)

    def test_failed_login_before_success(self):
        # C03-A
        old = self._initial()
        failed, new = self._race(self._incorrect, self._login, between=lambda a, b: self._current(old))
        self.assertIsNone(failed)
        self.assertEqual(self.failures.qsize(), 1)
        self._current(new, old)

    def test_failed_login_after_success(self):
        # C03-B
        old = self._initial()
        new, failed = self._race(self._login, self._incorrect)
        self.assertIsNone(failed)
        self.assertEqual(self.failures.qsize(), 1)
        self._current(new, old)

    def test_stale_logout_waits_for_replacement(self):
        # C04-A
        old = self._initial()
        new, removed = self._race(self._login, self._logout, blocked_on=STATE)
        self.assertIs(removed, False)
        self.assertNotIn(USER, self.traces[1])
        self._current(new, old)

    def test_replacement_waits_for_committed_logout(self):
        # C04-B
        old = self._initial()
        removed, new = self._race(
            self._logout, self._login, blocked_on=STATE, between=lambda a, b: self._missing(old),
        )
        self.assertIs(removed, True)
        self.assertNotIn(USER, self.traces[0])
        self._current(new, old)

    def test_stale_activity_waits_for_replacement(self):
        # C05-A
        old = self._initial()
        new, activity = self._race(self._login, self._activity)
        self.assertEqual(activity.status, SessionStatus.GENERATION_MISMATCH)
        self._current(new, old)

    def test_replacement_after_valid_activity(self):
        # C05-B
        old = self._initial()

        def between(activity, new):
            self.assertTrue(activity.is_valid)
            self.assertTrue(self._state() == (
                old.generation, old.authenticated_at, activity.inactivity_deadline - IDLE,
            ))
            self.assertGreaterEqual(new.authenticated_at, self._state()[2])

        _, new = self._race(self._activity, self._login, between=between)
        self._current(new, old)

    def test_activity_waiting_on_state_expires_before_release(self):
        # C06: set a single committed deadline after all three connections are ready.
        self._initial()
        deadline = before = after = initial = None

        def prepare():
            nonlocal deadline, initial
            now, = _query("SELECT clock_timestamp()")
            deadline = now + timedelta(seconds=8)
            initial = (self.generation, now - timedelta(hours=1), deadline - IDLE)
            AccountSessionState.objects.filter(pk=self.pk).update(
                authenticated_at=initial[1], last_activity_at=initial[2],
            )
            self.assertTrue(self._state() == initial)

        def hold_state():
            return AccountSessionState.objects.select_for_update().get(pk=self.pk).pk

        def cross_deadline(locked, observed, holder, contender, abort):
            nonlocal before, after
            self.assertEqual(locked, self.pk)
            before = observed
            self.assertLess(before, deadline)
            end = monotonic() + 15
            while monotonic() < end and not abort.wait(0.1):
                after, blocked = _blocking_sample(holder, contender)
                self.assertTrue(blocked)
                if after >= deadline:
                    return
            self.fail("The original deadline was not crossed during the lock wait")

        _, result = self._race(
            hold_state, self._activity, blocked_on=STATE, prepare=prepare, during=cross_deadline,
        )
        self.assertLess(self.traces[1].index(STATE), self.traces[1].index("clock"))
        self.assertEqual(result.status, SessionStatus.INACTIVITY_EXPIRED)
        self.assertEqual(result.effective_deadline, deadline)
        self.assertTrue(self._state() == initial)
        self._validate(self.generation, SessionStatus.INACTIVITY_EXPIRED)
        print(f"C06 blocked relative to deadline: {(before - deadline).total_seconds():+.6f}s, "
              f"{(after - deadline).total_seconds():+.6f}s")

    def test_deactivation_waits_for_login_and_revokes_authority(self):
        # C07-A
        new, count = self._race(self._login, self._deactivate, blocked_on="write-user", inactive=True)
        self.assertEqual(count, 1)
        self._missing(new, inactive=True)

    def test_login_waits_for_deactivation_and_is_rejected(self):
        # C07-B: _race also checks the still-committed active state while A holds the update.
        old = self._initial()
        count, result = self._race(self._deactivate, self._login, inactive=True)
        self.assertEqual(count, 1)
        self.assertIsNone(result)
        self._missing(old, inactive=True)

    def test_reactivation_does_not_restore_waiting_activity(self):
        # C08-A
        old = self._initial()
        count, result = self._race(self._deactivate, self._activity, after_release=self._reactivate)
        self.assertEqual(count, 1)
        self.assertEqual(result.status, SessionStatus.STATE_MISSING)
        self._missing(old)

    def _pending_login(self, change):
        old = self._initial()

        def transition():
            if change:
                self._change_password()
            self._reactivate()

        count, result = self._race(
            self._deactivate, self._login, after_release=transition, changed=change,
            between=lambda a, b: self._missing(old),
        )
        self.assertEqual(count, 1)
        trace = self.traces[1]
        self.assertLess(trace.index(USER), trace.index("read-user"))
        return old, result

    def test_pending_login_after_reactivation_uses_fresh_proof(self):
        # C08-B
        old, new = self._pending_login(False)
        self._current(new, old)

    def test_pending_login_rejects_credentials_changed_during_transition(self):
        # C08-B with evidence that was valid before the transition.
        old, result = self._pending_login(True)
        self.assertIsNone(result)
        self._missing(old)

    def test_reactivation_after_concurrent_login_keeps_authority_revoked(self):
        # C08-C
        new, count = self._race(self._login, self._deactivate, blocked_on="write-user", inactive=True)
        self.assertEqual(count, 1)
        self._missing(new, inactive=True)
        self._reactivate()
        self._missing(new)

    def _verify_passwords(self, valid, invalid):
        user = authenticate_application_user(None, email=EMAIL, password=valid)
        self.assertEqual(user.pk, self.pk)
        self.assertIsNone(authenticate_application_user(None, email=EMAIL, password=invalid))

    def test_committed_password_change_rejects_waiting_old_password(self):
        # C09-A
        old = self._initial()
        _, result = self._race(self._change_password, self._login, changed=True)
        self.assertIsNone(result)
        self._verify_passwords(self.replacement, self.secret)
        self._current(old)

    def test_password_change_after_login_preserves_new_password(self):
        # C09-B: automatic authority revocation is deferred to Step 5.
        new, _ = self._race(self._login, self._change_password, blocked_on="write-user", changed=True)
        self._verify_passwords(self.replacement, self.secret)
        self._current(new)

    def test_locked_technical_upgrade_cannot_overwrite_later_password(self):
        # C09-C complements the standalone backend's conditional upgrade test.
        def algorithm():
            return identify_hasher(User.objects.get(pk=self.pk).password).algorithm

        def between(authority, unused):
            self.assertEqual(algorithm(), "pbkdf2_sha256")
            self._current(authority)

        self.assertEqual(algorithm(), "md5")
        with self.settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.PBKDF2PasswordHasher", FAST]):
            new, _ = self._race(
                self._login, self._change_password, blocked_on="write-user", changed=True, between=between,
            )
            self._verify_passwords(self.replacement, self.secret)
            self._current(new)

    def test_rolled_back_password_change_allows_original_credentials(self):
        # C09-D
        _, new = self._race(self._change_password, self._login, rollback=True)
        self._verify_passwords(self.secret, self.replacement)
        self._current(new)

    def test_administrative_revocation_before_fresh_login(self):
        # C10-A
        old = self._initial()
        removed, new = self._race(self._revoke, self._login, between=lambda a, b: self._missing(old))
        self.assertIs(removed, True)
        self._current(new, old)

    def test_administrative_revocation_after_login(self):
        # C10-B
        old = self._initial()
        new, removed = self._race(self._login, self._revoke, between=lambda a, b: self._current(a, old))
        self.assertIs(removed, True)
        self._missing(old, new)

    def _uncommitted(self, candidate, *args):
        self._validate(candidate.generation, SessionStatus.GENERATION_MISMATCH)
        self._validate(self.generation, SessionStatus.VALID)

    def _restored_activity(self, old, activity):
        self.assertTrue(activity.is_valid)
        self.assertTrue(self._state() == (
            old.generation, old.authenticated_at, activity.inactivity_deadline - IDLE,
        ))
        self._validate(old.generation, SessionStatus.VALID)

    def test_replacement_rollback_restores_waiting_authority(self):
        # C11-A
        old = self._initial()
        candidate, activity = self._race(self._login, self._activity, rollback=True, during=self._uncommitted)
        self._restored_activity(old, activity)
        self._validate(candidate.generation, SessionStatus.GENERATION_MISMATCH)

    def test_replacement_commit_rejects_waiting_old_activity(self):
        # C11-B
        old = self._initial()
        new, activity = self._race(self._login, self._activity, during=self._uncommitted)
        self.assertEqual(activity.status, SessionStatus.GENERATION_MISMATCH)
        self._current(new, old)

    def test_rolled_back_logout_restores_waiting_authority(self):
        # C11-C
        old = self._initial()
        removed, activity = self._race(self._logout, self._activity, blocked_on=STATE, rollback=True)
        self.assertIs(removed, True)
        self._restored_activity(old, activity)

    def test_concurrent_tab_activity_preserves_latest_timestamp(self):
        # C12: read A's committed timestamp while B's later activity is still private.
        old = self._initial()

        def between(first, second):
            self.assertTrue(first.is_valid and second.is_valid)
            self.assertTrue(self._state() == (
                old.generation, old.authenticated_at, first.inactivity_deadline - IDLE,
            ))

        first, last = self._race(self._activity, self._activity, between=between)
        self.assertGreaterEqual(first.inactivity_deadline, old.last_activity_at + IDLE)
        self.assertGreaterEqual(last.inactivity_deadline, first.inactivity_deadline)
        self.assertEqual(first.absolute_deadline, old.authenticated_at + LIFETIME)
        self.assertEqual(last.absolute_deadline, first.absolute_deadline)
        self.assertEqual(last.effective_deadline, min(last.absolute_deadline, last.inactivity_deadline))
        self._restored_activity(old, last)
        self.assertEqual(AccountSessionState.objects.filter(pk=self.pk).count(), 1)
