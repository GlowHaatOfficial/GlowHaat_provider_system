"""One entry point for writing audit rows, so call sites stay short."""

from __future__ import annotations

from typing import Any

from django.db import models

from apps.audit.models import AuditLog, AuditSource


def record(
    *,
    action: str,
    actor=None,
    actor_role: str = "",
    organization=None,
    branch=None,
    obj: models.Model | None = None,
    previous_value: Any = None,
    new_value: Any = None,
    reason: str = "",
    approved_by=None,
    source: str = AuditSource.VENDOR_APP,
    customer_notified: bool | None = None,
    **metadata: Any,
) -> AuditLog:
    return AuditLog.objects.create(
        action=action,
        actor=actor,
        actor_role=actor_role,
        organization=organization,
        branch=branch,
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_id=str(getattr(obj, "pk", "") or ""),
        previous_value=previous_value,
        new_value=new_value,
        reason=reason,
        approved_by=approved_by,
        source=source,
        customer_notified=customer_notified,
        metadata=metadata or {},
    )


def record_from_scope(scope, *, action: str, **kwargs):
    """Convenience wrapper that fills actor/role/org/branch from a RequestScope."""
    kwargs.setdefault("actor", scope.membership.user)
    kwargs.setdefault("actor_role", scope.role)
    kwargs.setdefault("organization", scope.organization)
    kwargs.setdefault("branch", scope.branch)
    return record(action=action, **kwargs)
