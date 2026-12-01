"""Onboarding gate, branch approval and restriction lifecycle."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.audit import services as audit
from apps.common.enums import (
    BranchStatus,
    DocumentStatus,
    OnboardingStatus,
    RestrictionType,
)
from apps.common.models import PlatformConfig
from apps.common.utils import add_months
from apps.organizations.models import (
    Branch,
    OnboardingEvent,
    Restriction,
    VendorOrganization,
)

SUBMITTABLE = {
    OnboardingStatus.DRAFT,
    OnboardingStatus.CORRECTION_REQUIRED,
}


def _record_status(organization, to_status, actor=None, reason=""):
    event = OnboardingEvent.objects.create(
        organization=organization,
        from_status=organization.onboarding_status,
        to_status=to_status,
        actor=actor,
        reason=reason,
    )
    audit.record(
        action="onboarding.status_changed",
        actor=actor,
        organization=organization,
        obj=organization,
        previous_value={"status": organization.onboarding_status},
        new_value={"status": to_status},
        reason=reason,
    )
    organization.onboarding_status = to_status
    return event


@transaction.atomic
def submit_onboarding(*, organization: VendorOrganization, actor=None) -> VendorOrganization:
    """6.1 -- Draft/Correction required -> Submitted (or Resubmitted)."""
    if organization.onboarding_status not in SUBMITTABLE:
        raise ValidationError(
            {"detail": f"Cannot submit from status '{organization.onboarding_status}'."}
        )
    missing = missing_onboarding_items(organization)
    if missing:
        raise ValidationError({"missing": missing})

    target = (
        OnboardingStatus.RESUBMITTED
        if organization.onboarding_status == OnboardingStatus.CORRECTION_REQUIRED
        else OnboardingStatus.SUBMITTED
    )
    _record_status(organization, target, actor)
    organization.submitted_at = timezone.now()
    organization.save(update_fields=["onboarding_status", "submitted_at", "updated_at"])
    return organization


def missing_onboarding_items(organization: VendorOrganization) -> list[str]:
    """ONB-02/ONB-04 -- what is still missing before review and activation."""
    missing: list[str] = []
    if not organization.legal_name:
        missing.append("legal_name")
    if not (organization.contact_phone or organization.contact_email):
        missing.append("contact")
    if not organization.branches.exists():
        missing.append("branch")
    if not organization.settlement_accounts.exists():
        missing.append("settlement_account")

    required_documents = {"agreement", "settlement_account"}
    if organization.is_independent:
        required_documents |= {"owner_nid", "profile_photo"}
    else:
        required_documents |= {"owner_nid", "trade_licence"}
    present = set(organization.documents.values_list("document_type", flat=True))
    missing += sorted(f"document:{item}" for item in required_documents - present)
    return missing


@transaction.atomic
def review_onboarding(
    *, organization: VendorOrganization, decision: str, actor, reason: str = ""
) -> VendorOrganization:
    """GlowHaat-side decision: approve, request correction or reject (ONB-03)."""
    if not getattr(actor, "is_glowhaat_staff", False):
        raise PermissionDenied("Only GlowHaat staff may review verification.")
    mapping = {
        "approve": OnboardingStatus.APPROVED,
        "correction": OnboardingStatus.CORRECTION_REQUIRED,
        "reject": OnboardingStatus.REJECTED,
    }
    if decision not in mapping:
        raise ValidationError({"decision": f"Expected one of {sorted(mapping)}."})
    if decision in {"correction", "reject"} and not reason:
        raise ValidationError({"reason": "A recorded reason is required (ONB-03, ONB-07)."})

    _record_status(organization, mapping[decision], actor, reason)
    organization.review_note = reason
    if decision == "approve":
        organization.approved_at = timezone.now()
    organization.save(
        update_fields=["onboarding_status", "review_note", "approved_at", "updated_at"]
    )
    return organization


@transaction.atomic
def activate_organization(*, organization: VendorOrganization, actor) -> VendorOrganization:
    """ONB-04 -- activation gate; also starts the commission waiver clock (12.5)."""
    if not getattr(actor, "is_glowhaat_staff", False):
        raise PermissionDenied("Only GlowHaat staff may activate a vendor.")
    if organization.onboarding_status != OnboardingStatus.APPROVED:
        raise ValidationError({"detail": "Only an approved organization can be activated."})
    unapproved = organization.documents.exclude(status=DocumentStatus.APPROVED).exists()
    if unapproved:
        raise ValidationError({"detail": "All documents must be approved before activation."})

    _record_status(organization, OnboardingStatus.ACTIVATED, actor)
    now = timezone.now()
    organization.activated_at = now

    # 12.5 -- the two commission-free months start from this vendor's own
    # activation date, and the waiver window must be recorded.
    config = PlatformConfig.load()
    waived_so_far = VendorOrganization.objects.filter(waiver_starts_on__isnull=False).count()
    if organization.waiver_eligible or waived_so_far < config.launch_waiver_vendor_limit:
        organization.waiver_eligible = True
        organization.waiver_starts_on = timezone.localdate()
        organization.waiver_ends_on = add_months(
            organization.waiver_starts_on, config.launch_waiver_months
        )

    organization.save(
        update_fields=[
            "onboarding_status",
            "activated_at",
            "waiver_eligible",
            "waiver_starts_on",
            "waiver_ends_on",
            "updated_at",
        ]
    )
    return organization


@transaction.atomic
def request_branch(*, scope, **fields) -> Branch:
    """4.2 -- vendor creates the request; GlowHaat approval activates it."""
    branch = Branch(
        organization=scope.organization,
        status=BranchStatus.PENDING_APPROVAL,
        requested_at=timezone.now(),
        **fields,
    )
    branch.full_clean(exclude=["organization"])
    branch.save()
    audit.record_from_scope(
        scope, action="branch.requested", obj=branch, new_value={"name": branch.name}
    )
    return branch


@transaction.atomic
def review_branch(*, branch: Branch, decision: str, actor, reason: str = "") -> Branch:
    if not getattr(actor, "is_glowhaat_staff", False):
        raise PermissionDenied("Only GlowHaat staff may approve a branch.")
    mapping = {
        "approve": BranchStatus.ACTIVE,
        "correction": BranchStatus.CORRECTION_REQUIRED,
        "reject": BranchStatus.REJECTED,
    }
    if decision not in mapping:
        raise ValidationError({"decision": f"Expected one of {sorted(mapping)}."})
    previous = branch.status
    branch.status = mapping[decision]
    branch.review_note = reason
    if decision == "approve":
        branch.approved_at = timezone.now()
        branch.approved_by = actor
    branch.save(update_fields=["status", "review_note", "approved_at", "approved_by", "updated_at"])
    audit.record(
        action="branch.reviewed",
        actor=actor,
        organization=branch.organization,
        branch=branch,
        obj=branch,
        previous_value={"status": previous},
        new_value={"status": branch.status},
        reason=reason,
    )
    return branch


@transaction.atomic
def close_branch(*, scope, branch: Branch, permanent: bool = False, note: str = "") -> Branch:
    """19.2 -- temporary closure blocks new bookings; permanent needs GlowHaat."""
    if permanent and not getattr(scope.membership.user, "is_glowhaat_staff", False):
        raise PermissionDenied("Permanent closure requires GlowHaat confirmation.")
    previous = branch.status
    branch.status = (
        BranchStatus.PERMANENTLY_CLOSED if permanent else BranchStatus.TEMPORARILY_CLOSED
    )
    branch.closure_note = note
    branch.closed_at = timezone.now()
    branch.save(update_fields=["status", "closure_note", "closed_at", "updated_at"])
    impose_restriction(
        organization=branch.organization,
        branch=branch,
        restriction_type=RestrictionType.TEMPORARY_CLOSURE,
        reason=note or "Vendor closure",
        actor=scope.membership.user,
    )
    audit.record_from_scope(
        scope,
        action="branch.closed",
        obj=branch,
        previous_value={"status": previous},
        new_value={"status": branch.status},
        reason=note,
    )
    return branch


@transaction.atomic
def reopen_branch(*, scope, branch: Branch) -> Branch:
    if branch.status != BranchStatus.TEMPORARILY_CLOSED:
        raise ValidationError({"detail": "Only a temporarily closed branch can reopen."})
    branch.status = BranchStatus.ACTIVE
    branch.closure_note = ""
    branch.closed_at = None
    branch.save(update_fields=["status", "closure_note", "closed_at", "updated_at"])
    for restriction in Restriction.objects.filter(
        branch=branch, restriction_type=RestrictionType.TEMPORARY_CLOSURE, lifted_at__isnull=True
    ):
        lift_restriction(restriction=restriction, actor=scope.membership.user, reason="Reopened")
    audit.record_from_scope(scope, action="branch.reopened", obj=branch)
    return branch


@transaction.atomic
def impose_restriction(
    *, organization, restriction_type: str, reason: str = "", branch=None, actor=None, **metadata
) -> Restriction:
    existing = Restriction.objects.filter(
        organization=organization,
        branch=branch,
        restriction_type=restriction_type,
        lifted_at__isnull=True,
    ).first()
    if existing:
        return existing
    restriction = Restriction.objects.create(
        organization=organization,
        branch=branch,
        restriction_type=restriction_type,
        reason=reason,
        imposed_by=actor,
        metadata=metadata or {},
    )
    audit.record(
        action="restriction.imposed",
        actor=actor,
        organization=organization,
        branch=branch,
        obj=restriction,
        new_value={"type": restriction_type},
        reason=reason,
    )
    return restriction


@transaction.atomic
def lift_restriction(*, restriction: Restriction, actor=None, reason: str = "") -> Restriction:
    if restriction.lifted_at is not None:
        return restriction
    restriction.lifted_at = timezone.now()
    restriction.lifted_by = actor
    restriction.save(update_fields=["lifted_at", "lifted_by", "updated_at"])
    audit.record(
        action="restriction.lifted",
        actor=actor,
        organization=restriction.organization,
        branch=restriction.branch,
        obj=restriction,
        reason=reason,
    )
    return restriction
