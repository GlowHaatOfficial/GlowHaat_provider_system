from __future__ import annotations

from rest_framework import serializers

from apps.organizations.models import (
    Branch,
    OnboardingEvent,
    Restriction,
    SettlementAccount,
    VendorOrganization,
    VerificationDocument,
)


class VendorOrganizationSerializer(serializers.ModelSerializer):
    # 20.3 -- sensitive identifiers are written, never read back in full.
    trade_licence_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    owner_nid_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    masked_trade_licence = serializers.CharField(read_only=True)
    masked_owner_nid = serializers.CharField(read_only=True)
    accepts_new_bookings = serializers.SerializerMethodField()

    class Meta:
        model = VendorOrganization
        fields = (
            "id",
            "legal_name",
            "display_name",
            "vendor_type",
            "description",
            "logo",
            "cover",
            "contact_email",
            "contact_phone",
            "trade_licence_number",
            "owner_nid_number",
            "masked_trade_licence",
            "masked_owner_nid",
            "onboarding_status",
            "assisted_onboarding",
            "submitted_at",
            "approved_at",
            "activated_at",
            "review_note",
            "waiver_eligible",
            "waiver_starts_on",
            "waiver_ends_on",
            "reliability_band",
            "accepts_new_bookings",
        )
        read_only_fields = (
            "vendor_type",
            "onboarding_status",
            "assisted_onboarding",
            "submitted_at",
            "approved_at",
            "activated_at",
            "review_note",
            "waiver_eligible",
            "waiver_starts_on",
            "waiver_ends_on",
            "reliability_band",
        )

    def get_accepts_new_bookings(self, obj) -> bool:
        return obj.accepts_new_bookings()


class BranchSerializer(serializers.ModelSerializer):
    accepts_new_bookings = serializers.SerializerMethodField()
    is_customer_visible = serializers.SerializerMethodField()

    class Meta:
        model = Branch
        fields = (
            "id",
            "organization",
            "name",
            "is_primary",
            "status",
            "address_line",
            "area",
            "city",
            "postcode",
            "latitude",
            "longitude",
            "phone",
            "email",
            "operating_hours",
            "requested_at",
            "approved_at",
            "review_note",
            "closure_note",
            "closed_at",
            "reliability_band",
            "accepts_new_bookings",
            "is_customer_visible",
        )
        read_only_fields = (
            "organization",
            "status",
            "requested_at",
            "approved_at",
            "review_note",
            "closed_at",
            "reliability_band",
        )

    def get_accepts_new_bookings(self, obj) -> bool:
        return obj.accepts_new_bookings()

    def get_is_customer_visible(self, obj) -> bool:
        return obj.is_customer_visible()


class VerificationDocumentSerializer(serializers.ModelSerializer):
    reference_number = serializers.CharField(write_only=True, required=False, allow_blank=True)
    masked_reference = serializers.CharField(read_only=True)

    class Meta:
        model = VerificationDocument
        fields = (
            "id",
            "organization",
            "branch",
            "document_type",
            "file",
            "reference_number",
            "masked_reference",
            "issued_on",
            "expires_on",
            "status",
            "review_note",
            "renewal_deadline",
            "created_at",
        )
        read_only_fields = ("organization", "status", "review_note", "renewal_deadline")


class SettlementAccountSerializer(serializers.ModelSerializer):
    account_number = serializers.CharField(write_only=True)
    masked_account_number = serializers.CharField(read_only=True)

    class Meta:
        model = SettlementAccount
        fields = (
            "id",
            "organization",
            "account_type",
            "account_name",
            "account_number",
            "masked_account_number",
            "bank_name",
            "bank_branch",
            "routing_number",
            "mfs_provider",
            "is_default",
            "is_approved",
            "approved_at",
        )
        read_only_fields = ("organization", "is_approved", "approved_at")


class RestrictionSerializer(serializers.ModelSerializer):
    is_active = serializers.BooleanField(read_only=True)
    hides_from_search = serializers.BooleanField(read_only=True)

    class Meta:
        model = Restriction
        fields = (
            "id",
            "organization",
            "branch",
            "restriction_type",
            "reason",
            "expected_until",
            "lifted_at",
            "is_active",
            "hides_from_search",
            "created_at",
        )
        read_only_fields = fields


class OnboardingEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = OnboardingEvent
        fields = ("id", "from_status", "to_status", "reason", "created_at")
        read_only_fields = fields


class OnboardingStateSerializer(serializers.Serializer):
    status = serializers.CharField()
    missing = serializers.ListField(child=serializers.CharField())
    can_submit = serializers.BooleanField()
    history = OnboardingEventSerializer(many=True)


class ReviewDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=["approve", "correction", "reject"])
    reason = serializers.CharField(required=False, allow_blank=True)


class BranchClosureSerializer(serializers.Serializer):
    permanent = serializers.BooleanField(default=False)
    note = serializers.CharField(required=False, allow_blank=True)
