from __future__ import annotations

from rest_framework import serializers

from apps.bookings.models import (
    AdditionalServiceRequest,
    Booking,
    BookingChange,
    BookingService,
    Customer,
    TimingEvent,
)
from apps.common.enums import BookingSource, Role


class CustomerSerializer(serializers.ModelSerializer):
    """16 -- vendor-facing customer records are read-only and auto-generated.

    Contact details are masked for the Professional role, which may see only the
    minimum needed to deliver the service (16.1).
    """

    class Meta:
        model = Customer
        fields = (
            "id",
            "full_name",
            "phone",
            "email",
            "gender",
            "age",
            "advance_payment_required",
            "is_platform_customer",
        )
        read_only_fields = fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        scope = self.context.get("scope")
        if scope is not None and scope.role == Role.PROFESSIONAL:
            data["phone"] = ""
            data["email"] = ""
        return data


class TimingEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = TimingEvent
        fields = ("id", "event_type", "occurred_at", "actor", "metadata")
        read_only_fields = fields


class BookingServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="vendor_service.name", read_only=True)
    professional_name = serializers.CharField(
        source="professional.display_name", read_only=True, default=None
    )
    active_seconds = serializers.IntegerField(read_only=True)
    elapsed_seconds = serializers.IntegerField(read_only=True)
    duration_variance_minutes = serializers.FloatField(read_only=True)
    timing_events = TimingEventSerializer(many=True, read_only=True)

    class Meta:
        model = BookingService
        fields = (
            "id",
            "booking",
            "vendor_service",
            "service_name",
            "professional",
            "professional_name",
            "customer_selected_professional",
            "scheduled_start",
            "scheduled_end",
            "expected_duration_minutes",
            "price",
            "status",
            "otp_verified_at",
            "started_at",
            "finished_at",
            "paused_seconds",
            "active_seconds",
            "elapsed_seconds",
            "duration_variance_minutes",
            "is_addon",
            "anomaly_flagged",
            "anomaly_note",
            "excluded_from_analytics",
            "timing_events",
        )
        read_only_fields = fields


class BookingChangeSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingChange
        fields = (
            "id",
            "change_type",
            "requested_by",
            "override_required",
            "approved_by",
            "affected_professional",
            "previous_value",
            "new_value",
            "reason",
            "customer_notified",
            "created_at",
        )
        read_only_fields = fields


class BookingSerializer(serializers.ModelSerializer):
    customer = CustomerSerializer(read_only=True)
    services = BookingServiceSerializer(many=True, read_only=True)
    amount_paid = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    amount_due = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    is_off_platform = serializers.BooleanField(read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Booking
        fields = (
            "id",
            "organization",
            "branch",
            "branch_name",
            "customer",
            "source",
            "external_reference",
            "status",
            "scheduled_start",
            "scheduled_end",
            "gross_amount",
            "discount_amount",
            "net_amount",
            "offer",
            "advance_required",
            "advance_amount",
            "amount_paid",
            "amount_due",
            "arrived_at",
            "completed_at",
            "cancelled_at",
            "cancellation_reason",
            "is_off_platform",
            "note",
            "services",
            "created_at",
        )
        read_only_fields = fields


class LineRequestSerializer(serializers.Serializer):
    service = serializers.UUIDField()
    start = serializers.DateTimeField()
    professional = serializers.UUIDField(required=False, allow_null=True)
    customer_selected = serializers.BooleanField(default=False)
    duration_minutes = serializers.IntegerField(required=False, min_value=5)


class BookingCreateSerializer(serializers.Serializer):
    """A GlowHaat booking (customer already exists) or an off-platform appointment."""

    customer = serializers.UUIDField(required=False)
    customer_details = serializers.DictField(required=False)
    source = serializers.ChoiceField(choices=BookingSource.choices, default=BookingSource.GLOWHAAT)
    external_reference = serializers.CharField(required=False, allow_blank=True)
    offer = serializers.UUIDField(required=False, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True)
    lines = LineRequestSerializer(many=True)
    allow_override = serializers.BooleanField(default=False)
    override_reason = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        if attrs["source"] == BookingSource.GLOWHAAT and not attrs.get("customer"):
            raise serializers.ValidationError(
                {"customer": "A GlowHaat booking needs an existing customer id."}
            )
        if attrs["source"] != BookingSource.GLOWHAAT and not attrs.get("customer_details"):
            if not attrs.get("customer"):
                raise serializers.ValidationError(
                    {
                        "customer_details": "Off-platform appointments need name, phone, "
                        "gender and age (9.2)."
                    }
                )
        return attrs


class RescheduleSerializer(serializers.Serializer):
    new_start = serializers.DateTimeField()
    reason = serializers.CharField(required=False, allow_blank=True)
    approve_override = serializers.BooleanField(default=False)


class CancelSerializer(serializers.Serializer):
    by_vendor = serializers.BooleanField(default=True)
    reason = serializers.CharField()
    professional = serializers.UUIDField(required=False, allow_null=True)


class OtpCodeSerializer(serializers.Serializer):
    code = serializers.CharField()


class ReassignSerializer(serializers.Serializer):
    professional = serializers.UUIDField()
    reason = serializers.CharField(required=False, allow_blank=True)


class AdditionalServiceRequestSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="vendor_service.name", read_only=True)

    class Meta:
        model = AdditionalServiceRequest
        fields = (
            "id",
            "booking",
            "vendor_service",
            "service_name",
            "professional",
            "booking_service",
            "initiated_by_customer",
            "proposed_start",
            "proposed_duration_minutes",
            "price",
            "state",
            "rejection_reason",
            "created_at",
        )
        read_only_fields = fields


class AdditionalServiceCreateSerializer(serializers.Serializer):
    service = serializers.UUIDField()
    professional = serializers.UUIDField(required=False, allow_null=True)
    start = serializers.DateTimeField(required=False)
    initiated_by_customer = serializers.BooleanField(default=False)


class CalendarQuerySerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    professional = serializers.UUIDField(required=False)
    status = serializers.CharField(required=False)
    source = serializers.CharField(required=False)
