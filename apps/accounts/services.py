"""OTP issuing/verification and the invitation flow.

Nothing here ever returns a stored secret: ``issue_otp`` hands the raw code to
the caller exactly once so it can be delivered, and only the hash is persisted
(AUTH-07).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.accounts.models import Invitation, Membership, OtpCode, User
from apps.audit import services as audit
from apps.common.enums import InvitationStatus, OtpChannel, OtpPurpose
from apps.common.models import PlatformConfig


class OtpError(ValidationError):
    pass


@dataclass
class IssuedOtp:
    otp: OtpCode
    code: str  # raw code; deliver and discard


def _random_code(length: int) -> str:
    return "".join(secrets.choice("0123456789") for _ in range(length))


def _target_fields(target) -> tuple[str, str]:
    if target is None:
        return "", ""
    return target.__class__.__name__, str(target.pk)


@transaction.atomic
def issue_otp(
    *,
    identifier: str,
    purpose: str,
    channel: str = OtpChannel.EMAIL,
    user: User | None = None,
    target=None,
) -> IssuedOtp:
    config = PlatformConfig.load()
    target_type, target_id = _target_fields(target)

    previous = OtpCode.objects.filter(
        identifier=identifier,
        purpose=purpose,
        target_type=target_type,
        target_id=target_id,
        consumed_at__isnull=True,
    ).order_by("-created_at")

    live = previous.first()
    resend_count = 0
    if live is not None:
        resend_count = live.resend_count + 1
        if resend_count > config.otp_max_resends and not live.is_expired:
            raise OtpError({"detail": "Resend limit reached. Try again later."})
        # A resend invalidates the previous code (5.4 step 6).
        previous.update(consumed_at=timezone.now())

    code = _random_code(config.otp_length)
    otp = OtpCode(
        user=user,
        identifier=identifier,
        channel=channel,
        purpose=purpose,
        expires_at=timezone.now() + timedelta(seconds=config.otp_ttl_seconds),
        resend_count=resend_count,
        target_type=target_type,
        target_id=target_id,
    )
    otp.set_code(code)
    otp.save()

    audit.record(
        action="otp.issued",
        actor=user,
        obj=otp,
        new_value={"purpose": purpose, "channel": channel, "resend_count": resend_count},
    )
    return IssuedOtp(otp=otp, code=code)


@transaction.atomic
def verify_otp(
    *, identifier: str, purpose: str, code: str, target=None, user: User | None = None
) -> OtpCode:
    config = PlatformConfig.load()
    target_type, target_id = _target_fields(target)
    otp = (
        OtpCode.objects.select_for_update()
        .filter(
            identifier=identifier,
            purpose=purpose,
            target_type=target_type,
            target_id=target_id,
            consumed_at__isnull=True,
        )
        .order_by("-created_at")
        .first()
    )
    if otp is None:
        audit.record(action="otp.verify_failed", actor=user, new_value={"reason": "not_found"})
        raise OtpError({"detail": "No active code. Request a new one."})
    if otp.is_expired:
        audit.record(
            action="otp.verify_failed", actor=user, obj=otp, new_value={"reason": "expired"}
        )
        raise OtpError({"detail": "Code expired. Request a new one."})

    otp.attempts += 1
    if otp.attempts > config.otp_max_attempts:
        otp.consumed_at = timezone.now()
        otp.save(update_fields=["attempts", "consumed_at", "updated_at"])
        audit.record(
            action="otp.verify_failed", actor=user, obj=otp, new_value={"reason": "attempts"}
        )
        raise OtpError({"detail": "Too many attempts. Request a new code."})

    if not otp.check_code(code):
        otp.save(update_fields=["attempts", "updated_at"])
        audit.record(
            action="otp.verify_failed",
            actor=user,
            obj=otp,
            new_value={"reason": "mismatch", "attempts": otp.attempts},
        )
        raise OtpError({"detail": "Incorrect code."})

    otp.consumed_at = timezone.now()
    otp.save(update_fields=["attempts", "consumed_at", "updated_at"])
    audit.record(action="otp.verified", actor=user or otp.user, obj=otp)
    return otp


# --------------------------------------------------------------------------- #
# Invitations (5.3, 5.4)
# --------------------------------------------------------------------------- #


@transaction.atomic
def create_invitation(
    *,
    scope,
    role: str,
    full_name: str,
    email=None,
    phone=None,
    branch=None,
    custom_permissions=None,
) -> tuple[Invitation, str]:
    membership: Membership = scope.membership
    if not membership.may_invite(role):
        raise PermissionDenied(f"Role '{membership.role}' may not invite '{role}'.")
    if not email and not phone:
        raise ValidationError({"detail": "An email address or mobile number is required."})

    target_branch = branch or scope.branch or membership.branch
    if membership.branch_id and target_branch and target_branch.id != membership.branch_id:
        raise PermissionDenied("You may only invite people into your assigned branch.")

    invitation = Invitation(
        organization=scope.organization,
        branch=target_branch,
        role=role,
        full_name=full_name,
        email=email or None,
        phone=phone or None,
        custom_permissions=custom_permissions or [],
        invited_by=membership.user,
    )
    raw_token = invitation.issue_token()
    invitation.save()

    audit.record_from_scope(
        scope,
        action="invitation.created",
        obj=invitation,
        new_value={"role": role, "branch": str(target_branch.id) if target_branch else None},
    )
    return invitation, raw_token


@transaction.atomic
def resend_invitation(*, scope, invitation: Invitation) -> tuple[Invitation, str]:
    if invitation.status != InvitationStatus.PENDING:
        raise ValidationError({"detail": "Only a pending invitation can be resent."})
    invitation.status = InvitationStatus.SUPERSEDED
    invitation.save(update_fields=["status", "updated_at"])

    replacement = Invitation(
        organization=invitation.organization,
        branch=invitation.branch,
        role=invitation.role,
        full_name=invitation.full_name,
        email=invitation.email,
        phone=invitation.phone,
        custom_permissions=invitation.custom_permissions,
        invited_by=scope.membership.user,
        supersedes=invitation,
    )
    raw_token = replacement.issue_token()
    replacement.save()
    audit.record_from_scope(scope, action="invitation.resent", obj=replacement)
    return replacement, raw_token


@transaction.atomic
def revoke_invitation(*, scope, invitation: Invitation) -> Invitation:
    if invitation.status != InvitationStatus.PENDING:
        raise ValidationError({"detail": "Only a pending invitation can be revoked."})
    invitation.status = InvitationStatus.REVOKED
    invitation.save(update_fields=["status", "updated_at"])
    audit.record_from_scope(scope, action="invitation.revoked", obj=invitation)
    return invitation


def find_usable_invitation(invitation_id, raw_token: str) -> Invitation:
    invitation = Invitation.objects.filter(id=invitation_id).first()
    if invitation is None or not invitation.check_token(raw_token):
        raise ValidationError({"detail": "Invalid invitation."})
    if not invitation.is_usable:
        raise ValidationError({"detail": f"Invitation is {invitation.status}."})
    return invitation


@transaction.atomic
def accept_invitation(
    *, invitation: Invitation, channel: str, code: str, password: str | None, pin: str | None
) -> Membership:
    """Verify the chosen identifier, create the credential, attach the membership."""
    identifier = invitation.email if channel == OtpChannel.EMAIL else invitation.phone
    if not identifier:
        raise ValidationError({"detail": f"This invitation has no {channel} identifier."})

    verify_otp(
        identifier=identifier,
        purpose=OtpPurpose.INVITATION,
        code=code,
        target=invitation,
    )
    if not password and not pin:
        raise ValidationError({"detail": "Set a password or a PIN."})

    user = User.objects.filter(
        Q(email__iexact=invitation.email or "\x00") | Q(phone=invitation.phone or "\x00")
    ).first()
    if user is None:
        user = User(
            email=invitation.email or None,
            phone=invitation.phone or None,
            full_name=invitation.full_name,
        )
    if password:
        user.set_password(password)
    if pin:
        user.set_pin(pin)
    if channel == OtpChannel.EMAIL:
        user.email_verified = True
    else:
        user.phone_verified = True
    user.is_active = True
    user.save()

    membership, _created = Membership.objects.update_or_create(
        user=user,
        organization=invitation.organization,
        branch=invitation.branch,
        role=invitation.role,
        defaults={
            "custom_permissions": invitation.custom_permissions,
            "is_active": True,
            "invited_by": invitation.invited_by,
            "deactivated_at": None,
        },
    )

    invitation.status = InvitationStatus.ACCEPTED
    invitation.accepted_at = timezone.now()
    invitation.accepted_user = user
    invitation.save(update_fields=["status", "accepted_at", "accepted_user", "updated_at"])

    audit.record(
        action="invitation.accepted",
        actor=user,
        actor_role=membership.role,
        organization=invitation.organization,
        branch=invitation.branch,
        obj=invitation,
        new_value={"channel": channel},
    )
    return membership
