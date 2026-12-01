from __future__ import annotations

from rest_framework import serializers

from apps.catalog.models import (
    MasterService,
    MasterServiceCategory,
    Offer,
    ServicePriceOverride,
    VendorService,
)


class MasterServiceCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = MasterServiceCategory
        fields = ("id", "name", "name_bn", "display_order")
        read_only_fields = fields


class MasterServiceSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)

    class Meta:
        model = MasterService
        fields = (
            "id",
            "category",
            "category_name",
            "name",
            "name_bn",
            "description",
            "default_duration_minutes",
        )
        read_only_fields = fields


class ServicePriceOverrideSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServicePriceOverride
        fields = (
            "id",
            "vendor_service",
            "branch",
            "professional",
            "price",
            "duration_minutes",
        )


class VendorServiceSerializer(serializers.ModelSerializer):
    price_overrides = ServicePriceOverrideSerializer(many=True, read_only=True)
    is_custom = serializers.BooleanField(read_only=True)
    is_publishable = serializers.BooleanField(read_only=True)

    class Meta:
        model = VendorService
        fields = (
            "id",
            "organization",
            "master_service",
            "name",
            "name_bn",
            "description",
            "base_price",
            "expected_duration_minutes",
            "branches",
            "approval_status",
            "approval_note",
            "is_active",
            "is_custom",
            "is_publishable",
            "price_overrides",
            "created_at",
        )
        read_only_fields = ("organization", "approval_status", "approval_note", "created_at")

    def validate(self, attrs):
        # CAT-04 -- duration, price and description are required to publish.
        if self.instance is None:
            for field in ("base_price", "expected_duration_minutes"):
                if attrs.get(field) in (None, ""):
                    raise serializers.ValidationError({field: "Required."})
        return attrs


class OfferSerializer(serializers.ModelSerializer):
    is_live = serializers.SerializerMethodField()

    class Meta:
        model = Offer
        fields = (
            "id",
            "organization",
            "name",
            "name_bn",
            "offer_type",
            "value",
            "max_discount_amount",
            "min_booking_value",
            "services",
            "branches",
            "starts_at",
            "ends_at",
            "is_active",
            "suspended_by_glowhaat",
            "suspension_reason",
            "is_live",
            "created_at",
        )
        read_only_fields = (
            "organization",
            "suspended_by_glowhaat",
            "suspension_reason",
            "created_at",
        )

    def get_is_live(self, obj) -> bool:
        return obj.is_live()


class OfferQuoteSerializer(serializers.Serializer):
    offer = serializers.UUIDField()
    name = serializers.CharField()
    offer_type = serializers.CharField()
    discount = serializers.DecimalField(max_digits=12, decimal_places=2)
    final_amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    recommended = serializers.BooleanField()


class OfferEligibilityRequestSerializer(serializers.Serializer):
    services = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)
    branch = serializers.UUIDField(required=False)
    booking_value = serializers.DecimalField(max_digits=12, decimal_places=2)
    when = serializers.DateTimeField(required=False)
