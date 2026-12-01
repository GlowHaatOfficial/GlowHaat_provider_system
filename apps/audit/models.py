"""Append-only audit trail (handover doc 20.1, 20.2).

Minimum fields are fixed by the product plan: actor identity, actor role,
organization, branch, affected record, action, previous value, new value,
reason, timestamp, source/channel, approval identity and customer-notification
status. Rows are never updated or deleted by application code.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.models import BaseModel


class AuditSource(models.TextChoices):
    VENDOR_APP = "vendor_app", _("Vendor app")
    CUSTOMER_APP = "customer_app", _("Customer app")
    ADMIN = "glowhaat_admin", _("GlowHaat admin")
    SYSTEM = "system", _("System / scheduled job")
    GATEWAY = "payment_gateway", _("Payment gateway callback")


class AuditLog(BaseModel):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_entries",
    )
    actor_role = models.CharField(max_length=32, blank=True)
    organization = models.ForeignKey(
        "organizations.VendorOrganization",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_entries",
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_entries",
    )
    action = models.CharField(max_length=80, db_index=True)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    previous_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    reason = models.TextField(blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_approvals",
    )
    source = models.CharField(
        max_length=24, choices=AuditSource.choices, default=AuditSource.VENDOR_APP
    )
    customer_notified = models.BooleanField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = _("audit entry")
        verbose_name_plural = _("audit entries")
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["organization", "-created_at"]),
            models.Index(fields=["object_type", "object_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.action} on {self.object_type}:{self.object_id}"
