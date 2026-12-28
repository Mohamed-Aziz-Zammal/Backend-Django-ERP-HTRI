from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.contrib.sessions.backends.base import UpdateError
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_variables
from rest_framework.exceptions import ParseError, UnsupportedMediaType
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.authentication import SessionAuthentication
from rest_framework.views import APIView

from .authentication import validate_application_credentials
from .models import User
from .session_http import (
    GENERATION, api_error, attach_user, end_session, login_transition, persist_login, session_error,
)
from .session_services import establish_session_authority, record_session_activity
from .throttling import LoginLimit, limit_activity, limit_source


def invalid(**errors):
    return api_error("validation_error", "Le contenu de la requête est invalide.", 400, errors=errors)


@method_decorator([never_cache, csrf_protect], name="dispatch")
class AuthView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    parser_classes = [JSONParser]
    fields = set()

    def handle_exception(self, exc):
        if isinstance(exc, (DatabaseError, UpdateError)):
            return api_error("service_unavailable", "Service temporairement indisponible.", 503)
        if isinstance(exc, (ParseError, UnsupportedMediaType)):
            return invalid()
        return super().handle_exception(exc)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method == "POST":
            if not isinstance(request.data, dict) or request.data.keys() - self.fields:
                raise ParseError()


class CsrfView(AuthView):
    def get(self, request):
        return JsonResponse({"csrfToken": get_token(request._request)})


class LoginView(AuthView):
    authentication_classes = [SessionAuthentication]
    fields = {"email", "password"}

    @sensitive_variables()
    def post(self, request):
        raw = request._request
        blocked = limit_source(raw)
        if blocked:
            return blocked
        try:
            email, password = validate_application_credentials(**request.data)
        except ValidationError as exc:
            return invalid(**exc.message_dict)
        limit = LoginLimit(raw, "email", email)
        blocked = limit.check()
        if blocked:
            return blocked
        with login_transition(raw, email=email):
            authority = establish_session_authority(
                raw, email=email, password=password,
                expected_user_id=getattr(raw, "_switch_target", -1) if raw.user.is_authenticated else None,
            )
            if authority is None:
                limit.failed()
                return api_error("invalid_credentials", "Adresse électronique ou mot de passe incorrect.", 400)
            attach_user(raw, User.objects.get(pk=authority.user_id), authority)
            response = JsonResponse({"authenticated": True, "csrfToken": get_token(raw)})
            return persist_login(raw, authority, response)


class LogoutView(AuthView):
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        end_session(request._request)
        return HttpResponse(status=204)


class ActivityView(AuthView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def post(self, request):
        generation = request.session.get(GENERATION)
        blocked = limit_activity(generation)
        if blocked:
            return blocked
        result = record_session_activity(user_id=request.user.pk, generation=generation)
        if not result.is_valid:
            return session_error(result.status)
        return HttpResponse(status=204)
