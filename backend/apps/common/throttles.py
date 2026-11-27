"""Scoped rate-limiting throttles."""

from rest_framework.throttling import AnonRateThrottle


class LoginRateThrottle(AnonRateThrottle):
    scope = "auth_login"


class RegisterRateThrottle(AnonRateThrottle):
    scope = "auth_register"


class RefreshRateThrottle(AnonRateThrottle):
    scope = "auth_refresh"
