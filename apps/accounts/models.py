"""Individual user accounts, role memberships, invitations and OTP.

Product rules encoded here (handover doc 5):

* ORG-02 -- every vendor-side person has an individual account; there is no
  shared vendor credential.
* AUTH-03 -- password or a minimum six-digit PIN after initial verification.
* AUTH-06 -- login with a verified email **or** a verified mobile number.
* AUTH-07 -- nobody can read another user's password, PIN or OTP: only hashes
  are stored, and raw codes are returned once to the delivery channel.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import PermissionsMixin
from django.core.validators import RegexValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.common import capabilities as caps
from apps.common.enums import (
    InvitationStatus,
    OtpChannel,
    OtpPurpose,
    Role,
)
from apps.common.models import BaseModel, PlatformConfig

phone_validator = RegexValidator(
    regex=r"^\+?8801[3-9]\d{8}$|^01[3-9]\d{8}$",
    message=_("Enter a valid Bangladeshi mobile number."),
)


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create(self, email, phone, password, **extra):
        if not email and not phone:
            raise ValueError("A user needs an email address or a mobile number.")
        user = self.model(
            email=self.normalize_email(email) if email else None,
            phone=phone or None,
            **extra,
        )
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email=None, phone=None, password=None, **extra):
        extra.setdefault("is_staff", False)
        extra.setdefault("is_superuser", False)
        return self._create(email, phone, password, **extra)

    def create_superuser(self, email=None, phone=None, password=None, **extra):
        extra.update(is_staff=True, is_superuser=True, is_glowhaat_staff=True)
        return self._create(email, phone, password, **extra)


class User(BaseModel, AbstractBaseUser, PermissionsMixin):
    class Language(models.TextChoices):
        BANGLA = "bn", _("Bangla")
        ENGLISH = "en", _("English")

    email = models.EmailField(_("email address"), unique=True, null=True, blank=True)
    phone = models.CharField(
        _("mobile number"),
        max_length=20,
        unique=True,
        null=True,
        blank=True,
        validators=[phone_validator],
    )
    full_name = models.CharField(max_length=150)
    email_verified = models.BooleanField(default=False)
    phone_verified = models.BooleanField(default=False)
    pin_hash = models.CharField(max_length=128, blank=True, editable=False)
    # 18.2: language is per user and must not change other users in the org.
    language = models.CharField(max_length=2, choices=Language.choices, default=Language.BANGLA)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    is_glowhaat_staff = models.BooleanField(
        default=False, help_text=_("GlowHaat-side administrator, not a vendor user.")
    )
    deactivated_at = models.DateTimeField(null=True, blank=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        verbose_name = _("user")
        verbose_name_plural = _("users")
        ordering = ("full_name",)

    def __str__(self) -> str:
        return self.full_name or self.email or self.phone or str(self.pk)

    # --- PIN support (AUTH-03) ---
    def set_pin(self, raw_pin: str) -> None:
        minimum = PlatformConfig.load().min_pin_length
        if not raw_pin.isdigit() or len(raw_pin) < minimum:
            raise ValueError(f"PIN must be at least {minimum} digits.")
        self.pin_hash = make_password(raw_pin)

    def check_pin(self, raw_pin: str) -> bool:
        if not self.pin_hash:
            return False
        return check_password(raw_pin, self.pin_hash)

    @property
    def has_pin(self) -> bool:
        return bool(self.pin_hash)

    def deactivate(self) -> None:
        """19.1 -- access stops immediately; history is never erased."""
        self.is_active = False
        self.deactivated_at = timezone.now()
        self.save(update_fields=["is_active", "deactivated_at", "updated_at"])
        self.memberships.update(is_active=False, deactivated_at=timezone.now())


class MembershipQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_active=True, user__is_active=True)


class Membership(BaseModel):
    """A person's role inside one vendor organization, optionally branch-scoped."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="memberships")
    organization = models.ForeignKey(
        "organizations.VendorOrganization",
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="memberships",
        help_text=_("Null for owner/central management (organization-wide)."),
    )
    role = models.CharField(max_length=32, choices=Role.choices)
    custom_permissions = models.JSONField(
        default=list,
        blank=True,
        help_text=_("Grantable extras only; branch scope can never be widened."),
    )
    is_active = models.BooleanField(default=True)
    invited_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="invited_memberships"
    )
    deactivated_at = models.DateTimeField(null=True, blank=True)

    objects = MembershipQuerySet.as_manager()

    class Meta:
        verbose_name = _("membership")
        verbose_name_plural = _("memberships")
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization", "branch", "role"],
                name="unique_user_org_branch_role",
            )
        ]
        indexes = [models.Index(fields=["organization", "role", "is_active"])]

    def __str__(self) -> str:
        scope = self.branch.name if self.branch else "all branches"
        return f"{self.user} - {self.get_role_display()} ({scope})"

    def capabilities(self) -> frozenset[str]:
        return caps.capabilities_for(self.role, self.custom_permissions or [])

    def has_capability(self, capability: str) -> bool:
        return capability in self.capabilities()

    def may_invite(self, role: str) -> bool:
        return role in caps.INVITABLE_ROLES.get(self.role, frozenset())


def _invitation_expiry():
    return timezone.now() + timedelta(hours=PlatformConfig.load().invitation_ttl_hours)


class Invitation(BaseModel):
    """Single-use, revocable invitation link (5.4). Only a hash is stored."""

    organization = models.ForeignKey(
        "organizations.VendorOrganization", on_delete=models.CASCADE, related_name="invitations"
    )
    branch = models.ForeignKey(
        "organizations.Branch",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="invitations",
    )
    role = models.CharField(max_length=32, choices=Role.choices)
    full_name = models.CharField(max_length=150)
    # Nullable on purpose: an invitation may carry an email, a mobile number
    # or both, and the recipient chooses the verification channel (AUTH-02).
    email = models.EmailField(null=True, blank=True)  # noqa: DJ001
    phone = models.CharField(  # noqa: DJ001
        max_length=20, null=True, blank=True, validators=[phone_validator]
    )
    custom_permissions = models.JSONField(default=list, blank=True)
    token_hash = models.CharField(max_length=128, editable=False)
    status = models.CharField(
        max_length=16, choices=InvitationStatus.choices, default=InvitationStatus.PENDING
    )
    invited_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="sent_invitations"
    )
    expires_at = models.DateTimeField(default=_invitation_expiry)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="accepted_invitations"
    )
    supersedes = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="superseded_by"
    )

    class Meta:
        verbose_name = _("invitation")
        verbose_name_plural = _("invitations")
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.full_name} as {self.get_role_display()} ({self.status})"

    @staticmethod
    def hash_token(raw_token: str) -> str:
        return make_password(raw_token)

    def check_token(self, raw_token: str) -> bool:
        return check_password(raw_token, self.token_hash)

    def issue_token(self) -> str:
        """Create the raw token, store only its hash, and return it once."""
        raw = secrets.token_urlsafe(32)
        self.token_hash = self.hash_token(raw)
        return raw

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    @property
    def is_usable(self) -> bool:
        return self.status == InvitationStatus.PENDING and not self.is_expired


class OtpCode(BaseModel):
    """OTP for verification, recovery, sensitive actions and service start.

    Attempts, expiry and resends are limited by PlatformConfig (AUTH-05) and
    every attempt is auditable (AUTH-08 / 10.4).
    """

    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.CASCADE, related_name="otp_codes"
    )
    identifier = models.CharField(max_length=120, db_index=True, help_text=_("Email or mobile."))
    channel = models.CharField(max_length=16, choices=OtpChannel.choices)
    purpose = models.CharField(max_length=24, choices=OtpPurpose.choices, db_index=True)
    code_hash = models.CharField(max_length=128, editable=False)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    resend_count = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    # Link to whatever the code unlocks: an invitation, a booking service line, ...
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        verbose_name = _("OTP code")
        verbose_name_plural = _("OTP codes")
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["purpose", "target_type", "target_id"])]

    def __str__(self) -> str:
        return f"{self.get_purpose_display()} for {self.identifier}"

    @property
    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at

    @property
    def is_consumed(self) -> bool:
        return self.consumed_at is not None

    def set_code(self, raw_code: str) -> None:
        self.code_hash = make_password(raw_code)

    def check_code(self, raw_code: str) -> bool:
        return check_password(raw_code, self.code_hash)


class UserDevice(BaseModel):
    """Device/session register for push delivery and new-device verification."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="devices")
    device_id = models.CharField(max_length=128)
    platform = models.CharField(max_length=16, blank=True)
    push_token = models.CharField(max_length=255, blank=True)
    is_trusted = models.BooleanField(default=False)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "device_id"], name="unique_user_device")
        ]

    def __str__(self) -> str:
        return f"{self.user} / {self.platform or 'device'}"
