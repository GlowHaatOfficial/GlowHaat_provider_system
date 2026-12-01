"""Domain enumerations.

Every status string in the product plan is modelled here so the Customer App,
Vendor App and GlowHaat Admin can agree on one vocabulary (handover doc 21.3).
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class VendorType(models.TextChoices):
    BUSINESS = "business", _("Registered business")
    INDEPENDENT = "independent", _("Independent professional")


class Role(models.TextChoices):
    """Fixed role templates (handover doc 5.1)."""

    OWNER = "owner", _("Owner")
    CENTRAL_MANAGEMENT = "central_management", _("Central management")
    BRANCH_MANAGER = "branch_manager", _("Branch manager")
    RECEPTIONIST = "receptionist", _("Receptionist")
    PROFESSIONAL = "professional", _("Professional")
    INDEPENDENT = "independent", _("Independent professional")


ORG_WIDE_ROLES = frozenset({Role.OWNER, Role.CENTRAL_MANAGEMENT})
BRANCH_SCOPED_ROLES = frozenset({Role.BRANCH_MANAGER, Role.RECEPTIONIST, Role.PROFESSIONAL})


class OnboardingStatus(models.TextChoices):
    """Draft -> Submitted -> Under review -> Correction -> Approved -> Activated."""

    DRAFT = "draft", _("Draft")
    SUBMITTED = "submitted", _("Submitted")
    UNDER_REVIEW = "under_review", _("Under review")
    CORRECTION_REQUIRED = "correction_required", _("Correction required")
    RESUBMITTED = "resubmitted", _("Resubmitted")
    APPROVED = "approved", _("Approved")
    ACTIVATED = "activated", _("Activated")
    REJECTED = "rejected", _("Rejected")
    CLOSED = "closed", _("Closed")


class BranchStatus(models.TextChoices):
    DRAFT = "draft", _("Draft")
    PENDING_APPROVAL = "pending_approval", _("Pending GlowHaat approval")
    CORRECTION_REQUIRED = "correction_required", _("Correction required")
    ACTIVE = "active", _("Active")
    REJECTED = "rejected", _("Rejected")
    TEMPORARILY_CLOSED = "temporarily_closed", _("Temporarily closed")
    PERMANENTLY_CLOSED = "permanently_closed", _("Permanently closed")


class DocumentType(models.TextChoices):
    OWNER_NID = "owner_nid", _("Owner NID")
    TRADE_LICENCE = "trade_licence", _("Trade licence")
    CERTIFICATE = "certificate", _("Certificate")
    PROFILE_PHOTO = "profile_photo", _("Profile photo")
    PORTFOLIO = "portfolio", _("Portfolio")
    SETTLEMENT_ACCOUNT = "settlement_account", _("Bank/MFS settlement account")
    AGREEMENT = "agreement", _("Signed agreement")
    OTHER = "other", _("Other")


class DocumentStatus(models.TextChoices):
    PENDING = "pending", _("Pending review")
    APPROVED = "approved", _("Approved")
    CORRECTION_REQUIRED = "correction_required", _("Correction required")
    REJECTED = "rejected", _("Rejected")
    EXPIRED = "expired", _("Expired")


class ServiceApprovalStatus(models.TextChoices):
    MASTER = "master", _("From master catalogue")
    PENDING_APPROVAL = "pending_approval", _("Custom - pending approval")
    APPROVED = "approved", _("Custom - approved")
    REJECTED = "rejected", _("Custom - rejected")
    SUSPENDED = "suspended", _("Suspended by GlowHaat")


class OfferType(models.TextChoices):
    FIXED = "fixed", _("Fixed amount discount")
    PERCENTAGE = "percentage", _("Percentage discount")
    BUNDLE = "bundle", _("Bundle")
    PACKAGE = "package", _("Package")


class BookingSource(models.TextChoices):
    GLOWHAAT = "glowhaat", _("GlowHaat marketplace")
    WALK_IN = "walk_in", _("Walk-in")
    PHONE = "phone", _("Phone")
    FACEBOOK = "facebook", _("Facebook")
    WHATSAPP = "whatsapp", _("WhatsApp")
    OTHER = "other", _("Other approved source")


class BookingStatus(models.TextChoices):
    """Booking-level lifecycle and exception statuses (10.1, 10.2)."""

    CONFIRMED = "confirmed", _("Confirmed")
    CUSTOMER_ARRIVED = "customer_arrived", _("Customer arrived")
    IN_SERVICE = "in_service", _("In service")
    PAYMENT_PENDING = "payment_pending", _("Payment pending")
    SERVICE_COMPLETED = "service_completed", _("Service completed")
    RESCHEDULED = "rescheduled", _("Rescheduled")
    CANCELLED_BY_CUSTOMER = "cancelled_by_customer", _("Cancelled by customer")
    CANCELLED_BY_VENDOR = "cancelled_by_vendor", _("Cancelled by vendor")
    CANCELLED_BY_GLOWHAAT = "cancelled_by_glowhaat", _("Cancelled by GlowHaat")
    CUSTOMER_NO_SHOW = "customer_no_show", _("Customer no-show")
    PROVIDER_UNAVAILABLE = "provider_unavailable", _("Vendor/professional unavailable")
    DISPUTED = "disputed", _("Disputed")


OPEN_BOOKING_STATUSES = frozenset(
    {
        BookingStatus.CONFIRMED,
        BookingStatus.CUSTOMER_ARRIVED,
        BookingStatus.IN_SERVICE,
        BookingStatus.PAYMENT_PENDING,
    }
)

#: Statuses that still reserve professional capacity.
BLOCKING_BOOKING_STATUSES = OPEN_BOOKING_STATUSES


class ServiceLineStatus(models.TextChoices):
    """Scheduled -> OTP verified -> Started <-> Paused -> Finished (10.3)."""

    SCHEDULED = "scheduled", _("Scheduled")
    OTP_VERIFIED = "otp_verified", _("OTP verified")
    STARTED = "started", _("Started")
    PAUSED = "paused", _("Paused")
    FINISHED = "finished", _("Finished")
    CANCELLED = "cancelled", _("Cancelled")


class TimingEventType(models.TextChoices):
    OTP_VERIFIED = "otp_verified", _("OTP verified")
    STARTED = "started", _("Started")
    PAUSED = "paused", _("Paused")
    RESUMED = "resumed", _("Resumed")
    FINISHED = "finished", _("Finished")


class OtpPurpose(models.TextChoices):
    INVITATION = "invitation", _("Invitation verification")
    LOGIN = "login", _("Login / new device")
    RECOVERY = "recovery", _("Account recovery")
    IDENTIFIER_CHANGE = "identifier_change", _("Identifier change")
    SERVICE_START = "service_start", _("Service start")
    ADDITIONAL_SERVICE = "additional_service", _("Additional service start")
    SENSITIVE_ACTION = "sensitive_action", _("Sensitive action")


class OtpChannel(models.TextChoices):
    EMAIL = "email", _("Email")
    MOBILE = "mobile", _("Mobile")
    CUSTOMER_APP = "customer_app", _("Customer app")


class InvitationStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    ACCEPTED = "accepted", _("Accepted")
    EXPIRED = "expired", _("Expired")
    REVOKED = "revoked", _("Revoked")
    SUPERSEDED = "superseded", _("Superseded by resend")


class PaymentKind(models.TextChoices):
    ADVANCE = "advance", _("Review-required 25% advance")
    FINAL = "final", _("Post-service payment")
    REFUND = "refund", _("Refund")
    ADJUSTMENT = "adjustment", _("Audited financial adjustment")


class PaymentMethod(models.TextChoices):
    CASH = "cash", _("Cash")
    CARD = "card", _("Card")
    MFS = "mfs", _("Mobile financial service")
    BANK = "bank", _("Bank transfer")
    OTHER = "other", _("Other approved channel")


class PaymentStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    CONFIRMED = "confirmed", _("Confirmed")
    FAILED = "failed", _("Failed")
    REVERSED = "reversed", _("Reversed")
    REFUNDED = "refunded", _("Refunded")


class CollectedBy(models.TextChoices):
    VENDOR_DIRECT = "vendor_direct", _("Collected directly by vendor")
    GLOWHAAT = "glowhaat", _("Collected by GlowHaat")


class InvoiceStatus(models.TextChoices):
    """Commission invoice ageing (12.5)."""

    DUE = "due", _("Due")
    WARNED = "warned", _("Warned after 72 hours")
    LATE_FEE_APPLIED = "late_fee_applied", _("Late fee applied after 7 days")
    RESTRICTED = "restricted", _("Restricted after 14 days")
    PAID = "paid", _("Paid")
    VOID = "void", _("Void")


class SettlementStatus(models.TextChoices):
    SCHEDULED = "scheduled", _("Scheduled (T+1)")
    PROCESSING = "processing", _("Processing")
    PAID = "paid", _("Paid")
    ON_HOLD = "on_hold", _("On hold")
    FAILED = "failed", _("Failed")


class ReliabilityBand(models.TextChoices):
    EXCELLENT = "excellent", _("Excellent")
    RELIABLE = "reliable", _("Reliable")
    MODERATE = "moderate", _("Moderate reliability")
    HIGHER_RISK = "higher_risk", _("Higher risk")
    REVIEW_REQUIRED = "review_required", _("Review required")
    LIMITED_HISTORY = "limited_history", _("Limited operating history")


class PenaltyIncident(models.TextChoices):
    EARLY_CANCELLATION = "early_cancellation", _("Early vendor cancellation")
    LATE_CANCELLATION = "late_cancellation", _("Late vendor cancellation")
    NO_SHOW = "no_show", _("Vendor/professional no-show")


#: Penalty weights (14.4). Thresholds live in PlatformConfig.
PENALTY_POINTS = {
    PenaltyIncident.EARLY_CANCELLATION: 1,
    PenaltyIncident.LATE_CANCELLATION: 3,
    PenaltyIncident.NO_SHOW: 5,
}


class RestrictionType(models.TextChoices):
    PENALTY_SUSPENSION = "penalty_suspension", _("Penalty-point suspension")
    COMMISSION_UNPAID = "commission_unpaid", _("Commission unpaid 14 days")
    DOCUMENT_EXPIRED = "document_expired", _("Verification document expired")
    TEMPORARY_CLOSURE = "temporary_closure", _("Temporary vendor closure")
    GLOWHAAT_REVIEW = "glowhaat_review", _("GlowHaat review")


class ComplaintType(models.TextChoices):
    SERVICE_QUALITY = "service_quality", _("Service quality or refund claim")
    PAYMENT = "payment", _("Payment or misrepresentation")
    SAFETY = "safety", _("Safety, fraud, harassment or privacy")


class ComplaintStatus(models.TextChoices):
    OPEN = "open", _("Open")
    INVESTIGATING = "investigating", _("Investigating")
    SUBSTANTIATED = "substantiated", _("Substantiated")
    UNSUBSTANTIATED = "unsubstantiated", _("Unsubstantiated")
    WITHDRAWN = "withdrawn", _("Withdrawn")
    CLOSED = "closed", _("Closed")


class TicketStatus(models.TextChoices):
    OPEN = "open", _("Open")
    ASSIGNED = "assigned", _("Assigned")
    IN_REVIEW = "in_review", _("In review")
    WAITING_VENDOR = "waiting_vendor", _("Waiting for vendor")
    WAITING_CUSTOMER = "waiting_customer", _("Waiting for customer")
    RESOLVED = "resolved", _("Resolved")
    CLOSED = "closed", _("Closed")


class TicketCategory(models.TextChoices):
    BOOKING = "booking", _("Booking")
    PAYMENT = "payment", _("Payment")
    COMMISSION = "commission", _("Commission invoice")
    VERIFICATION = "verification", _("Verification")
    BRANCH = "branch", _("Branch")
    PROFESSIONAL = "professional", _("Professional")
    REVIEW = "review", _("Review")
    GENERAL = "general", _("General")


class NotificationEvent(models.TextChoices):
    NEW_BOOKING = "new_booking", _("New booking")
    BOOKING_CHANGED = "booking_changed", _("Reschedule or cancellation")
    BOOKING_REMINDER = "booking_reminder", _("Upcoming booking")
    CUSTOMER_ARRIVED = "customer_arrived", _("Customer arrival")
    ADDITIONAL_SERVICE = "additional_service", _("Additional-service request")
    PAYMENT_RESULT = "payment_result", _("Payment success or failure")
    COMMISSION_INVOICE = "commission_invoice", _("Commission invoice")
    COMMISSION_OVERDUE = "commission_overdue", _("Commission overdue")
    REVIEW_OR_COMPLAINT = "review_or_complaint", _("Review, complaint or dispute")
    VERIFICATION_RESULT = "verification_result", _("Verification or branch approval")
    OFFER_EXPIRY = "offer_expiry", _("Offer expiry")
    RESTRICTION = "restriction", _("Account restriction or restoration")


class NotificationChannel(models.TextChoices):
    IN_APP = "in_app", _("In-app")
    PUSH = "push", _("Push")
    EMAIL = "email", _("Email")
