"""Scheduled organization jobs."""

from __future__ import annotations

from celery import shared_task
from django.utils import timezone

from apps.common.enums import DocumentStatus, RestrictionType
from apps.organizations.models import VerificationDocument
from apps.organizations.services import impose_restriction


@shared_task
def check_verification_document_expiry() -> dict[str, int]:
    """ONB-05/ONB-06 -- expiry triggers a renewal request, then blocks new bookings.

    Existing confirmed bookings are untouched: the restriction only gates new
    ones (19.3).
    """
    today = timezone.localdate()
    expired = VerificationDocument.objects.filter(expires_on__lt=today).exclude(
        status=DocumentStatus.EXPIRED
    )

    restricted = 0
    for document in expired.select_related("organization", "branch"):
        document.status = DocumentStatus.EXPIRED
        document.save(update_fields=["status", "updated_at"])
        if document.renewal_deadline and document.renewal_deadline < today:
            impose_restriction(
                organization=document.organization,
                branch=document.branch,
                restriction_type=RestrictionType.DOCUMENT_EXPIRED,
                reason=f"{document.get_document_type_display()} expired on {document.expires_on}.",
                document_id=str(document.id),
            )
            restricted += 1
    return {"expired": expired.count(), "restricted": restricted}
