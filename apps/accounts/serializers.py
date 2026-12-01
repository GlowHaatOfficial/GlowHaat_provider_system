from __future__ import annotations

from django.contrib.auth import authenticate
from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Invitation, Membership, User
from apps.common.enums import OtpChannel, OtpPurpose, Role


class UserSerializer(serializers.ModelSerializer):
    has_pin = serializers.BooleanField(read_only=True)

    class Meta:
        model = User
        fields = (
            "id",
            "full_name",
            "email",
            "phone",
            "email_verified",
            "phone_verified",
            "language",
            "has_pin",
            "is_active",
        )
        read_only_fields = ("email", "phone", "email_verified", "phone_verified", "is_active")


class MembershipSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)
    organization_name = serializers.CharField(source="organization.legal_name", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)
    capabilities = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        fields = (
            "id",
            "user",
            "organization",
            "organization_name",
            "branch",
            "branch_name",
            "role",
            "custom_permissions",
            "capabilities",
            "is_active",
            "created_at",
        )
        read_only_fields = ("organization", "created_at")

    def get_capabilities(self, obj: Membership) -> list[str]:
        return sorted(obj.capabilities())


class LoginSerializer(serializers.Serializer):
    """Login with a verified email or mobile number, using a password or PIN."""

    identifier = serializers.CharField()
    secret = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate(self, attrs):
        user = authenticate(
            self.context.get("request"),
            username=attrs["identifier"],
            password=attrs["secret"],
        )
        if user is None:
            raise serializers.ValidationError({"detail": "Invalid credentials."})
        attrs["user"] = user
        return attrs

    def tokens(self) -> dict[str, str]:
        refresh = RefreshToken.for_user(self.validated_data["user"])
        return {"refresh": str(refresh), "access": str(refresh.access_token)}


class OtpRequestSerializer(serializers.Serializer):
    identifier = serializers.CharField()
    purpose = serializers.ChoiceField(choices=OtpPurpose.choices)
    channel = serializers.ChoiceField(choices=OtpChannel.choices, default=OtpChannel.EMAIL)
    invitation = serializers.UUIDField(required=False)


class OtpVerifySerializer(serializers.Serializer):
    identifier = serializers.CharField()
    purpose = serializers.ChoiceField(choices=OtpPurpose.choices)
    code = serializers.CharField()


class SetPinSerializer(serializers.Serializer):
    pin = serializers.CharField(write_only=True)
    current_secret = serializers.CharField(write_only=True)

    def validate(self, attrs):
        user = self.context["request"].user
        if not (
            user.check_password(attrs["current_secret"]) or user.check_pin(attrs["current_secret"])
        ):
            raise serializers.ValidationError({"current_secret": "Incorrect."})
        return attrs


class LanguageSerializer(serializers.Serializer):
    language = serializers.ChoiceField(choices=User.Language.choices)


class InvitationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invitation
        fields = (
            "id",
            "organization",
            "branch",
            "role",
            "full_name",
            "email",
            "phone",
            "custom_permissions",
            "status",
            "invited_by",
            "expires_at",
            "accepted_at",
            "created_at",
        )
        read_only_fields = fields


class InvitationCreateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices)
    full_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(required=False, allow_null=True)
    phone = serializers.CharField(required=False, allow_null=True)
    branch = serializers.UUIDField(required=False, allow_null=True)
    custom_permissions = serializers.ListField(
        child=serializers.CharField(), required=False, default=list
    )

    def validate(self, attrs):
        if not attrs.get("email") and not attrs.get("phone"):
            raise serializers.ValidationError(
                {"detail": "Provide an email address, a mobile number, or both."}
            )
        return attrs


class InvitationAcceptSerializer(serializers.Serializer):
    invitation = serializers.UUIDField()
    token = serializers.CharField()
    channel = serializers.ChoiceField(choices=[OtpChannel.EMAIL, OtpChannel.MOBILE])
    code = serializers.CharField()
    password = serializers.CharField(required=False, allow_blank=True, write_only=True)
    pin = serializers.CharField(required=False, allow_blank=True, write_only=True)

    def validate(self, attrs):
        if not attrs.get("password") and not attrs.get("pin"):
            raise serializers.ValidationError({"detail": "Set a password or a PIN."})
        return attrs
