"""Internal authority for authenticated accounts, independent of Django session storage."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from uuid import UUID, uuid4

from django.contrib.auth.password_validation import validate_password
from django.db import connection, transaction
from django.db.models import DateTimeField, Func
from django.http import HttpRequest
from django.views.decorators.debug import sensitive_variables

from .authentication import authenticate_application_user, validate_application_credentials
from .models import AccountSessionState, User


ABSOLUTE_SESSION_LIFETIME = timedelta(hours=8)
SESSION_INACTIVITY_TIMEOUT = timedelta(minutes=30)
_EMAIL_BACKEND = "accounts.backends.ApplicationEmailBackend"


class SessionStatus(Enum):
    VALID = auto()
    UNAUTHENTICATED = auto()
    STATE_MISSING = auto()
    GENERATION_MISMATCH = auto()
    ABSOLUTE_EXPIRED = auto()
    INACTIVITY_EXPIRED = auto()
    ACCOUNT_INACTIVE = auto()
    INVALID_METADATA = auto()


@dataclass(frozen=True, slots=True)
class SessionValidation:
    status: SessionStatus
    absolute_deadline: datetime | None = None
    inactivity_deadline: datetime | None = None

    @property
    def is_valid(self) -> bool:
        return self.status is SessionStatus.VALID

    @property
    def effective_deadline(self) -> datetime | None:
        if self.absolute_deadline is None or self.inactivity_deadline is None:
            return None
        return min(self.absolute_deadline, self.inactivity_deadline)


@dataclass(frozen=True, slots=True)
class SessionAuthority:
    user_id: int
    backend: str
    generation: UUID = field(repr=False)
    authenticated_at: datetime
    last_activity_at: datetime


def _valid_user_id(value: object) -> bool:
    return type(value) is int and 0 < value <= 2**63 - 1


def _parse_generation(value: object) -> UUID | None:
    if isinstance(value, str):
        try:
            parsed = UUID(value)
        except ValueError:
            return None
        if str(parsed) != value:
            return None
        value = parsed
    return value if isinstance(value, UUID) and value.version == 4 else None


def _generation_for(user_id: int | None, generation: UUID | str | None) -> UUID | SessionValidation:
    if user_id is None:
        return SessionValidation(SessionStatus.UNAUTHENTICATED)
    parsed = _parse_generation(generation)
    if not _valid_user_id(user_id) or parsed is None:
        return SessionValidation(SessionStatus.INVALID_METADATA)
    return parsed


def _database_now() -> datetime:
    # A separate statement after locking avoids sampling time before a lock wait.
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def evaluate_session_expiration(
    *, authenticated_at: datetime, last_activity_at: datetime, now: datetime,
) -> SessionValidation:
    """Evaluate both deadlines in elapsed UTC time, without refreshing activity."""
    dates = authenticated_at, last_activity_at, now
    try:
        if any(not isinstance(d, datetime) or d.utcoffset() is None for d in dates):
            return SessionValidation(SessionStatus.INVALID_METADATA)
        start, activity, current = (d.astimezone(UTC) for d in dates)
        if not start <= activity <= current:
            return SessionValidation(SessionStatus.INVALID_METADATA)
        absolute = start + ABSOLUTE_SESSION_LIFETIME
        idle = activity + SESSION_INACTIVITY_TIMEOUT
    except (OverflowError, ValueError, TypeError):
        return SessionValidation(SessionStatus.INVALID_METADATA)

    if current >= absolute:
        status = SessionStatus.ABSOLUTE_EXPIRED
    elif current >= idle:
        status = SessionStatus.INACTIVITY_EXPIRED
    else:
        status = SessionStatus.VALID
    return SessionValidation(status, absolute, idle)


def _account_failure(user: User | None) -> SessionValidation | None:
    if user is None:
        return SessionValidation(SessionStatus.INVALID_METADATA)
    if not user.is_active:
        return SessionValidation(SessionStatus.ACCOUNT_INACTIVE)
    return None


def _state_failure(state: AccountSessionState | None, expected: UUID) -> SessionValidation | None:
    if state is None:
        return SessionValidation(SessionStatus.STATE_MISSING)
    if _parse_generation(state.generation) is None:
        return SessionValidation(SessionStatus.INVALID_METADATA)
    if state.generation != expected:
        return SessionValidation(SessionStatus.GENERATION_MISMATCH)
    return None


def validate_session_authority(
    *, user_id: int | None, generation: UUID | str | None,
) -> SessionValidation:
    """Read eligibility, authority and database time in a single fresh snapshot."""
    expected = _generation_for(user_id, generation)
    if isinstance(expected, SessionValidation):
        return expected
    user = (
        User.objects.filter(pk=user_id)
        .select_related("session_state")
        .only("is_active", "session_state__generation", "session_state__authenticated_at",
              "session_state__last_activity_at")
        .annotate(database_time=Func(function="clock_timestamp", output_field=DateTimeField()))
        .first()
    )
    failure = _account_failure(user)
    if failure:
        return failure
    # Only use the reverse relation populated by this query, never a caller's cache.
    state = getattr(user, "session_state", None)
    failure = _state_failure(state, expected)
    if failure:
        return failure
    return evaluate_session_expiration(
        authenticated_at=state.authenticated_at, last_activity_at=state.last_activity_at,
        now=user.database_time,
    )


def _lock_user(*, user_id: int | None = None, email: str | None = None) -> User | None:
    users = User.objects.select_for_update().only("is_active", "email")
    if user_id is not None:
        return users.filter(pk=user_id).first()
    return users.filter(email=email).first()


def _lock_state(user_id: int) -> AccountSessionState | None:
    return AccountSessionState.objects.select_for_update().filter(user_id=user_id).first()


def _replace_locked_authority(authenticated_user: User) -> SessionAuthority:
    """Requires the active user's row lock and verified identity and backend in this transaction."""
    state = _lock_state(authenticated_user.pk)
    now = _database_now()
    generation = uuid4()
    if state is None:
        AccountSessionState.objects.create(
            user_id=authenticated_user.pk, generation=generation,
            authenticated_at=now, last_activity_at=now,
        )
    else:
        state.generation = generation
        state.authenticated_at = state.last_activity_at = now
        state.save(update_fields=["generation", "authenticated_at", "last_activity_at"])
    return SessionAuthority(authenticated_user.pk, authenticated_user.backend, generation, now, now)


@sensitive_variables()
def establish_session_authority(
    request: HttpRequest | None, *, email: str | None = None, password: str | None = None,
    expected_user_id: int | None = None,
) -> SessionAuthority | None:
    """Authenticate under the intended account lock. The outermost commit makes it durable."""
    email, password = validate_application_credentials(email, password)
    if expected_user_id is not None and not _valid_user_id(expected_user_id):
        return None
    with transaction.atomic():
        locked = _lock_user(user_id=expected_user_id, email=email)
        if locked is not None and locked.email != email:
            return None

        # Keep Django's normal failure signal and dummy hashing even for an absent candidate.
        user = authenticate_application_user(request, email=email, password=password)
        if user is None:
            return None
        if (
            locked is None or user.pk != locked.pk or user.email != email
            or not locked.is_active or not user.is_active
            or getattr(user, "backend", None) != _EMAIL_BACKEND
        ):
            # A newly visible or substituted account must not retain a technical rehash.
            transaction.set_rollback(True)
            return None
        return _replace_locked_authority(user)


def record_session_activity(
    *, user_id: int | None, generation: UUID | str | None,
) -> SessionValidation:
    """Record an explicit activity only while the locked authority is current and valid."""
    expected = _generation_for(user_id, generation)
    if isinstance(expected, SessionValidation):
        return expected
    with transaction.atomic():
        failure = _account_failure(_lock_user(user_id=user_id))
        if failure:
            return failure
        state = _lock_state(user_id)
        failure = _state_failure(state, expected)
        if failure:
            return failure
        now = _database_now()
        result = evaluate_session_expiration(
            authenticated_at=state.authenticated_at, last_activity_at=state.last_activity_at, now=now,
        )
        if not result.is_valid or now == state.last_activity_at:
            return result
        updated = AccountSessionState.objects.filter(user_id=user_id, generation=expected).update(
            last_activity_at=now,
        )
        if updated != 1:
            raise RuntimeError("Échec de la mise à jour de l’activité verrouillée.")
        return evaluate_session_expiration(
            authenticated_at=state.authenticated_at, last_activity_at=now, now=now,
        )


def revoke_session_if_current(*, user_id: int | None, generation: UUID | str | None) -> bool:
    """Lock only the state. Never acquire a user lock after this comparison."""
    expected = _generation_for(user_id, generation)
    if isinstance(expected, SessionValidation):
        return False
    with transaction.atomic():
        state = _lock_state(user_id)
        if state is None or state.generation != expected:
            return False
        return state.delete()[0] > 0


def revoke_all_user_sessions(*, user_id: int) -> bool:
    """Revoke the account's global authority without accessing Django session records."""
    if not _valid_user_id(user_id):
        raise ValueError("Identifiant utilisateur invalide.")
    with transaction.atomic():
        if _lock_user(user_id=user_id) is None:
            return False
        state = _lock_state(user_id)
        return state is not None and state.delete()[0] > 0


@sensitive_variables()
@transaction.atomic
def change_account_password(*, user_id: int, password: str) -> None:
    """Trusted internal caller must authorize the reset before calling this service."""
    user = User.objects.select_for_update().get(pk=user_id)
    validate_password(password, user)
    user.set_password(password)
    user.save(update_fields=["password"])
    AccountSessionState.objects.filter(user_id=user_id).delete()
