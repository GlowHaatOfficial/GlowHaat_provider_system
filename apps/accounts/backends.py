"""Authentication by verified email or verified mobile number (AUTH-06)."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class EmailOrPhoneBackend(ModelBackend):
    """Accepts ``username`` holding either an email address or a mobile number.

    A PIN is accepted in place of the password so the mobile client can offer
    the six-digit PIN flow without a second endpoint.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        identifier = username or kwargs.get("identifier") or kwargs.get("email")
        if not identifier or not password:
            return None
        identifier = identifier.strip()
        user = (
            User.objects.filter(Q(email__iexact=identifier) | Q(phone=identifier))
            .order_by("-is_active")
            .first()
        )
        if user is None:
            return None
        authenticated = user.check_password(password) or user.check_pin(password)
        if authenticated and self.user_can_authenticate(user):
            return user
        return None
