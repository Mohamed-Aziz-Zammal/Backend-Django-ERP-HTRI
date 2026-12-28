"""Test equivalent of force_login for endpoints requiring session authority."""
from django.utils import timezone

from .models import AccountSessionState
from .session_http import GENERATION


def force_session(client, user):
    client.force_login(user)
    if user.is_active:
        now = timezone.now()
        state, _ = AccountSessionState.objects.get_or_create(
            user=user, defaults={"authenticated_at": now, "last_activity_at": now},
        )
        session = client.session
        session[GENERATION] = str(state.generation)
        session.save()
