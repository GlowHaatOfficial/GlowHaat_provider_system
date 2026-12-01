from __future__ import annotations

from rest_framework import serializers

from apps.professionals.models import (
    AssignmentDecision,
    AvailabilityException,
    AvailabilityRule,
    BlockedPeriod,
    Professional,
    ProfessionalService,
)


class ProfessionalServiceSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="vendor_service.name", read_only=True)

    class Meta:
        model = ProfessionalService
        fields = (
            "id",
            "professional",
            "vendor_service",
            "service_name",
            "is_qualified",
            "rating_average",
            "rating_count",
        )
        read_only_fields = ("rating_average", "rating_count")


class ProfessionalSerializer(serializers.ModelSerializer):
    professional_services = ProfessionalServiceSerializer(many=True, read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)

    class Meta:
        model = Professional
        fields = (
            "id",
            "organization",
            "branch",
            "branch_name",
            "user",
            "display_name",
            "specialization",
            "qualifications",
            "experience_years",
            "bio",
            "photo",
            "is_active",
            "professional_services",
            "created_at",
        )
        read_only_fields = ("organization", "created_at")


class AvailabilityRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = AvailabilityRule
        fields = (
            "id",
            "professional",
            "weekday",
            "start_time",
            "end_time",
            "effective_from",
            "effective_to",
            "is_active",
        )

    def validate(self, attrs):
        start = attrs.get("start_time") or getattr(self.instance, "start_time", None)
        end = attrs.get("end_time") or getattr(self.instance, "end_time", None)
        if start and end and start >= end:
            raise serializers.ValidationError({"end_time": "End time must be after start time."})
        return attrs


class AvailabilityExceptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AvailabilityException
        fields = (
            "id",
            "professional",
            "date",
            "start_time",
            "end_time",
            "is_available",
            "note",
        )


class BlockedPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = BlockedPeriod
        fields = ("id", "professional", "starts_at", "ends_at", "reason", "created_by")
        read_only_fields = ("created_by",)

    def validate(self, attrs):
        start = attrs.get("starts_at") or getattr(self.instance, "starts_at", None)
        end = attrs.get("ends_at") or getattr(self.instance, "ends_at", None)
        if start and end and start >= end:
            raise serializers.ValidationError({"ends_at": "End must be after start."})
        return attrs


class AssignmentDecisionSerializer(serializers.ModelSerializer):
    professional_name = serializers.CharField(source="professional.display_name", read_only=True)

    class Meta:
        model = AssignmentDecision
        fields = (
            "id",
            "booking_service",
            "professional",
            "professional_name",
            "method",
            "pool",
            "considered",
            "note",
            "created_at",
        )
        read_only_fields = fields


class AvailabilityQuerySerializer(serializers.Serializer):
    service = serializers.UUIDField()
    start = serializers.DateTimeField()
    duration_minutes = serializers.IntegerField(required=False, min_value=5)
    branch = serializers.UUIDField(required=False)


class AvailableProfessionalSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    display_name = serializers.CharField()
    specialization = serializers.CharField()
    price = serializers.DecimalField(max_digits=12, decimal_places=2)
    duration_minutes = serializers.IntegerField()
