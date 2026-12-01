"""DRF permission classes built on the role capability matrix."""

from __future__ import annotations

from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.common.scoping import resolve_scope


class IsVendorUser(BasePermission):
    """Authenticated and holding an active membership in a vendor organization."""

    message = "An active vendor membership is required."

    def has_permission(self, request, view) -> bool:
        if not (request.user and request.user.is_authenticated):
            return False
        resolve_scope(request)  # raises with a precise reason when not permitted
        return True


class HasCapability(IsVendorUser):
    """Check ``view.required_capability`` (or ``view.capability_map``).

    ``capability_map`` maps a DRF action (or "safe"/"unsafe") to a capability so
    one viewset can require different capabilities for read and write.
    """

    def has_permission(self, request, view) -> bool:
        if not super().has_permission(request, view):
            return False
        capability = self._required(request, view)
        if capability is None:
            return True
        scope = resolve_scope(request)
        if not scope.can(capability):
            self.message = f"Role '{scope.role}' lacks capability '{capability}'."
            return False
        return True

    @staticmethod
    def _required(request, view) -> str | None:
        capability_map = getattr(view, "capability_map", None) or {}
        action = getattr(view, "action", None)
        if action and action in capability_map:
            return capability_map[action]
        key = "safe" if request.method in SAFE_METHODS else "unsafe"
        if key in capability_map:
            return capability_map[key]
        return getattr(view, "required_capability", None)


class ReadOnly(BasePermission):
    def has_permission(self, request, view) -> bool:
        return request.method in SAFE_METHODS
