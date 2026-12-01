from __future__ import annotations

from rest_framework import serializers

from apps.reliability.models import (
    ImprovementSuggestion,
    PenaltyPoint,
    VendorScoreSnapshot,
)


class ImprovementSuggestionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ImprovementSuggestion
        fields = ("id", "code", "message", "message_bn", "evidence", "is_resolved", "created_at")
        read_only_fields = fields


class VendorClassificationSerializer(serializers.Serializer):
    """14.2 -- vendor-facing view: classification and advice, never the score."""

    scope = serializers.CharField()
    classification = serializers.CharField()
    trend = serializers.CharField()
    penalty_points = serializers.IntegerField()
    warning_threshold = serializers.IntegerField()
    suspension_threshold = serializers.IntegerField()
    suggestions = ImprovementSuggestionSerializer(many=True)


class VendorScoreSnapshotSerializer(serializers.ModelSerializer):
    """GlowHaat-only: exact score, components and inputs."""

    class Meta:
        model = VendorScoreSnapshot
        fields = (
            "id",
            "organization",
            "branch",
            "score",
            "band",
            "components",
            "inputs",
            "eligible_bookings",
            "window_start",
            "window_end",
            "created_at",
        )
        read_only_fields = fields


class PenaltyPointSerializer(serializers.ModelSerializer):
    class Meta:
        model = PenaltyPoint
        fields = (
            "id",
            "branch",
            "professional",
            "booking",
            "incident",
            "points",
            "reason",
            "occurred_at",
            "is_excluded",
        )
        read_only_fields = fields
