"""Bind Django browser sessions to the server-side authority."""
from contextlib import contextmanager

from django.contrib.auth import SESSION_KEY, login, logout
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import transaction
from django.http import JsonResponse
from django.utils.cache import patch_vary_headers
from django.utils.deprecation import MiddlewareMixin
from django.views.csrf import csrf_failure as django_csrf_failure

from .models import User
from .session_services import (
    ABSOLUTE_SESSION_LIFETIME, SessionStatus, record_session_activity,
    revoke_session_if_current, validate_session_authority,
)

GENERATION = "htri_auth_generation"
INVALID = ("session_invalid", "Session invalide. Veuillez vous reconnecter.")
ERRORS = {
    SessionStatus.UNAUTHENTICATED: ("authentication_required", "Veuillez vous connecter."),
    SessionStatus.ABSOLUTE_EXPIRED: ("session_expired", "La durée maximale de votre session est atteinte."),
    SessionStatus.INACTIVITY_EXPIRED: ("session_inactive", "Votre session a expiré après une période d’inactivité."),
    SessionStatus.GENERATION_MISMATCH: ("session_replaced", "Une nouvelle connexion a remplacé votre session."),
}


def api_error(code, detail, status=403, **extra):
    response = JsonResponse({"code": code, "detail": detail, **extra}, status=status)
    response["Cache-Control"] = "private, no-store"
    return response


def session_error(status):
    return api_error(*ERRORS.get(status, INVALID))


def csrf_failure(request, reason=""):
    if request.path_info.startswith("/api/"):
        return api_error("csrf_failed", "La vérification de sécurité a échoué. Veuillez actualiser la page.")
    return django_csrf_failure(request, reason)


class TransactionalSessionMiddleware(SessionMiddleware):
    def process_response(self, request, response):
        if getattr(request, "_login_persisted", False):
            return response
        if getattr(request, "_obsolete_session", False) and not request.session.modified:
            # A delayed rejected request must not delete a newer browser cookie.
            patch_vary_headers(response, ("Cookie",))
            return response
        return super().process_response(request, response)


@contextmanager
def login_transition(request, **identity):
    previous = request.user.pk if request.user.is_authenticated else None
    request._previous_authority = (previous, request.session.get(GENERATION))
    try:
        with transaction.atomic():
            if previous:
                # Serialize opposite switches A -> B and B -> A in the same order.
                target = User.objects.filter(**identity).values_list("pk", flat=True).first()
                list(User.objects.select_for_update().filter(pk__in=[previous, target])
                     .order_by("pk").values_list("pk", flat=True))
                request._switch_target = target
            yield
    except Exception:
        # A failed save/commit must never be retried by response middleware.
        request._login_persisted = True
        request.META["CSRF_COOKIE_NEEDS_UPDATE"] = False
        request.user = request._cached_user = request._acached_user = AnonymousUser()
        raise


def persist_login(request, authority, response):
    """Call inside the login transaction so a failed Django save rolls back replacement."""
    previous, generation = request._previous_authority
    if previous and previous != authority.user_id:
        revoke_session_if_current(user_id=previous, generation=generation)
    request.session[GENERATION] = str(authority.generation)
    request.session.set_expiry(authority.authenticated_at + ABSOLUTE_SESSION_LIFETIME)
    SessionMiddleware(lambda req: response).process_response(request, response)
    request._login_persisted = True
    return response


def attach_user(request, user, authority):
    # Django does not rotate an already authenticated same-user key on re-login.
    if request.session.get(SESSION_KEY) == str(user.pk):
        request.session.cycle_key()
    login(request, user, backend=authority.backend)


@transaction.atomic
def end_session(request):
    if request.user.is_authenticated:
        revoke_session_if_current(user_id=request.user.pk, generation=request.session.get(GENERATION))
        logout(request)


class AuthorityMiddleware(MiddlewareMixin):
    def process_request(self, request):
        request.authority_status = SessionStatus.UNAUTHENTICATED
        if SESSION_KEY not in request.session:
            return
        if request.user.is_authenticated:
            result = validate_session_authority(
                user_id=request.user.pk, generation=request.session.get(GENERATION),
            )
            request.authority_status = result.status
            if result.is_valid:
                return
        else:
            request.authority_status = SessionStatus.INVALID_METADATA
        request.user = request._cached_user = request._acached_user = AnonymousUser()
        request.session = type(request.session)()
        request._obsolete_session = True

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if match.namespace == "admin" and request.user.is_staff and request.method in ("GET", "POST"):
            if match.url_name not in {"login", "logout", "jsi18n", "autocomplete"}:
                result = record_session_activity(
                    user_id=request.user.pk, generation=request.session.get(GENERATION),
                )
                if not result.is_valid:
                    request.user = request._cached_user = request._acached_user = AnonymousUser()
        return None
