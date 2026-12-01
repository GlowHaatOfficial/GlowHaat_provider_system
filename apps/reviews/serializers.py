from __future__ import annotations

from rest_framework import serializers

from apps.common.enums import TicketCategory
from apps.reviews.models import (
    Complaint,
    Review,
    ReviewLine,
    SupportTicket,
    TicketMessage,
)


class ReviewLineSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(
        source="booking_service.vendor_service.name", read_only=True
    )
    professional_name = serializers.CharField(
        source="professional.display_name", read_only=True, default=None
    )

    class Meta:
        model = ReviewLine
        fields = (
            "id",
            "booking_service",
            "service_name",
            "professional",
            "professional_name",
            "rating",
            "comment",
        )
        read_only_fields = fields


class ReviewSerializer(serializers.ModelSerializer):
    lines = ReviewLineSerializer(many=True, read_only=True)

    class Meta:
        model = Review
        fields = (
            "id",
            "booking",
            "organization",
            "branch",
            "rating",
            "comment",
            "is_published",
            "lines",
            "created_at",
        )
        read_only_fields = fields


class ComplaintSerializer(serializers.ModelSerializer):
    class Meta:
        model = Complaint
        fields = (
            "id",
            "booking",
            "branch",
            "complaint_type",
            "status",
            "description",
            "raised_at",
            "within_window",
            "outcome",
            "refund_amount",
            "decided_at",
            "created_at",
        )
        read_only_fields = fields


class TicketMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = TicketMessage
        fields = ("id", "ticket", "author", "body", "attachment", "is_internal", "created_at")
        read_only_fields = ("author", "is_internal", "created_at")


class SupportTicketSerializer(serializers.ModelSerializer):
    messages = serializers.SerializerMethodField()

    class Meta:
        model = SupportTicket
        fields = (
            "id",
            "organization",
            "branch",
            "category",
            "subject",
            "description",
            "status",
            "priority",
            "created_by",
            "assigned_to",
            "booking",
            "payment",
            "commission_invoice",
            "professional",
            "review",
            "resolved_at",
            "closed_at",
            "reopened_at",
            "messages",
            "created_at",
        )
        read_only_fields = (
            "organization",
            "status",
            "created_by",
            "assigned_to",
            "resolved_at",
            "closed_at",
            "reopened_at",
            "created_at",
        )

    def get_messages(self, obj) -> list[dict]:
        # SUP-07 / 20.3 -- internal notes never reach the vendor app.
        request = self.context.get("request")
        is_glowhaat = bool(request and getattr(request.user, "is_glowhaat_staff", False))
        queryset = obj.messages.all() if is_glowhaat else obj.messages.filter(is_internal=False)
        return TicketMessageSerializer(queryset, many=True).data


class SupportTicketCreateSerializer(serializers.Serializer):
    category = serializers.ChoiceField(choices=TicketCategory.choices)
    subject = serializers.CharField(max_length=200)
    description = serializers.CharField()
    priority = serializers.ChoiceField(
        choices=SupportTicket.Priority.choices, default=SupportTicket.Priority.NORMAL
    )
    booking = serializers.UUIDField(required=False, allow_null=True)
    payment = serializers.UUIDField(required=False, allow_null=True)
    commission_invoice = serializers.UUIDField(required=False, allow_null=True)
    professional = serializers.UUIDField(required=False, allow_null=True)
    review = serializers.UUIDField(required=False, allow_null=True)


class RatingSummarySerializer(serializers.Serializer):
    scope = serializers.CharField()
    average = serializers.FloatField()
    count = serializers.IntegerField()
    breakdown = serializers.DictField()
