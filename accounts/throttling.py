"""Fixed windows, shared by the admin and API in the same cache."""
from time import time

from django.core.cache import cache
from django.utils.crypto import salted_hmac

from .session_http import api_error


def _key(*parts):
    return salted_hmac("accounts.limits", repr(parts), algorithm="sha256").hexdigest()


def _count(key, window):
    if cache.add(key, 1, timeout=window):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # The window expired between add and incr.
        cache.add(key, 1, timeout=window)
        return 1


def throttled(seconds):
    response = api_error("throttled", "Trop de tentatives. Veuillez réessayer ultérieurement.", 429)
    response["Retry-After"] = str(max(1, int(seconds) + 1))
    return response


def limit_activity(generation):
    if _count(_key("activity", generation), 60) > 12:
        return throttled(60)


def limit_source(request):
    if _count(_key("source", request.META.get("REMOTE_ADDR")), 300) > 120:
        return throttled(300)


class LoginLimit:
    def __init__(self, request, kind, identifier):
        self.identity = _key(kind, identifier)
        self.pair = _key(self.identity, request.META.get("REMOTE_ADDR"))

    def check(self):
        until = max(cache.get(key, 0) for key in [self.identity, self.pair])
        if until > time():
            return throttled(until - time())

    def failed(self):
        short = _count(self.pair + ":short", 300)
        long = _count(self.pair + ":long", 900)
        total = _count(self.identity + ":total", 900)
        if long >= 10 or short >= 5:
            delay = 300 if long >= 10 else 60
            cache.set(self.pair, time() + delay, timeout=delay)
        if total >= 15:
            delay = min(30 * (total - 14), 300)
            cache.set(self.identity, time() + delay, timeout=delay)
