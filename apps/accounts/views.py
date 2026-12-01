from __future__ import annotations

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts import serializers as s
from apps.accounts import services
from apps.accounts.models import Invitation, Membership
from apps.audit import services as audit
from apps.common import capabilities as caps
from apps.common.enums import InvitationStatus, OtpPurpose
from apps.common.permissions import HasCapability, IsVendorUser
from apps.common.scoping import resolve_scope
from apps.notifications import services as notify


class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "login"
    serializer_class = s.LoginSerializer

    @extend_schema(request=s.LoginSerializer, responses={200: dict})
    def post(self, request):
        serializer = s.LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        audit.record(action="auth.login", actor=user, obj=user)
        return Response(serializer.tokens())


class OtpRequestView(APIView):
    """Issue an OTP for invitation, login, recovery or a sensitive action."""

    permission_classes = [AllowAny]
    throttle_scope = "otp_request"
    serializer_class = s.OtpRequestSerializer

    @extend_schema(request=s.OtpRequestSerializer, responses={200: dict})
    def post(self, request):
        serializer = s.OtpRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        target = None
        if data["purpose"] == OtpPurpose.INVITATION:
            invitation_id = data.get("invitation")
            if not invitation_id:
                return Response(
                    {"detail": "invitation is required for this purpose."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            target = Invitation.objects.filter(
                id=invitation_id, status=InvitationStatus.PENDING
            ).first()
            if target is None:
                return Response(
                    {"detail": "Invalid invitation."}, status=status.HTTP_400_BAD_REQUEST
                )

        issued = services.issue_otp(
            identifier=data["identifier"],
            purpose=data["purpose"],
            channel=data["channel"],
            target=target,
        )
        notify.deliver_otp(identifier=data["identifier"], channel=data["channel"], code=issued.code)
        payload = {"detail": "Code sent.", "expires_at": issued.otp.expires_at}
        if settings.DEBUG:
            # Dev convenience only: never enabled with DEBUG=False.
            payload["debug_code"] = issued.code
        return Response(payload)


class OtpVerifyView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "otp_verify"
    serializer_class = s.OtpVerifySerializer

    @extend_schema(request=s.OtpVerifySerializer, responses={200: dict})
    def post(self, request):
        serializer = s.OtpVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.verify_otp(
            identifier=data["identifier"], purpose=data["purpose"], code=data["code"]
        )
        return Response({"detail": "Verified."})


class MeView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.UserSerializer

    @extend_schema(responses={200: dict})
    def get(self, request):
        memberships = (
            Membership.objects.active()
            .select_related("organization", "branch")
            .filter(user=request.user)
        )
        return Response(
            {
                "user": s.UserSerializer(request.user).data,
                "memberships": s.MembershipSerializer(memberships, many=True).data,
            }
        )

    @extend_schema(request=s.LanguageSerializer, responses={200: s.UserSerializer})
    def patch(self, request):
        serializer = s.LanguageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        request.user.language = serializer.validated_data["language"]
        request.user.save(update_fields=["language", "updated_at"])
        return Response(s.UserSerializer(request.user).data)


class SetPinView(APIView):
    permission_classes = [IsAuthenticated]
    serializer_class = s.SetPinSerializer

    @extend_schema(request=s.SetPinSerializer, responses={200: dict})
    def post(self, request):
        serializer = s.SetPinSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        try:
            request.user.set_pin(serializer.validated_data["pin"])
        except ValueError as exc:
            return Response({"pin": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        request.user.save(update_fields=["pin_hash", "updated_at"])
        audit.record(action="auth.pin_set", actor=request.user, obj=request.user)
        return Response({"detail": "PIN updated."})


class InvitationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Invite users, resend and revoke (5.3, 5.4)."""

    permission_classes = [HasCapability]
    required_capability = caps.INVITE_USERS
    serializer_class = s.InvitationSerializer
    queryset = Invitation.objects.select_related("organization", "branch").all()
    filterset_fields = ("status", "role", "branch")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        qs = super().get_queryset().filter(organization=scope.organization)
        if scope.branch is not None:
            qs = qs.filter(branch=scope.branch)
        return qs

    @extend_schema(request=s.InvitationCreateSerializer, responses={201: s.InvitationSerializer})
    def create(self, request):
        scope = resolve_scope(request)
        serializer = s.InvitationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        branch = None
        if data.get("branch"):
            branch = scope.organization.branches.filter(id=data["branch"]).first()
            if branch is None:
                return Response({"branch": "Not found."}, status=status.HTTP_400_BAD_REQUEST)

        invitation, raw_token = services.create_invitation(
            scope=scope,
            role=data["role"],
            full_name=data["full_name"],
            email=data.get("email"),
            phone=data.get("phone"),
            branch=branch,
            custom_permissions=data.get("custom_permissions") or [],
        )
        notify.deliver_invitation(invitation=invitation, token=raw_token)
        body = s.InvitationSerializer(invitation).data
        if settings.DEBUG:
            body["debug_token"] = raw_token
        return Response(body, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def resend(self, request, pk=None):
        scope = resolve_scope(request)
        invitation = self.get_object()
        replacement, raw_token = services.resend_invitation(scope=scope, invitation=invitation)
        notify.deliver_invitation(invitation=replacement, token=raw_token)
        body = s.InvitationSerializer(replacement).data
        if settings.DEBUG:
            body["debug_token"] = raw_token
        return Response(body)

    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        scope = resolve_scope(request)
        invitation = services.revoke_invitation(scope=scope, invitation=self.get_object())
        return Response(s.InvitationSerializer(invitation).data)


class InvitationAcceptView(APIView):
    """Public endpoint: verify the chosen identifier and create the credential."""

    permission_classes = [AllowAny]
    throttle_scope = "otp_verify"
    serializer_class = s.InvitationAcceptSerializer

    @extend_schema(request=s.InvitationAcceptSerializer, responses={201: s.MembershipSerializer})
    def post(self, request):
        serializer = s.InvitationAcceptSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        invitation = services.find_usable_invitation(data["invitation"], data["token"])
        membership = services.accept_invitation(
            invitation=invitation,
            channel=data["channel"],
            code=data["code"],
            password=data.get("password") or None,
            pin=data.get("pin") or None,
        )
        return Response(s.MembershipSerializer(membership).data, status=status.HTTP_201_CREATED)


class MembershipViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """Role and branch changes take effect immediately and are logged (5.4)."""

    permission_classes = [IsVendorUser]
    serializer_class = s.MembershipSerializer
    queryset = Membership.objects.select_related("user", "organization", "branch").all()
    filterset_fields = ("role", "branch", "is_active")

    def get_queryset(self):
        scope = resolve_scope(self.request)
        qs = super().get_queryset().filter(organization=scope.organization)
        if scope.branch is not None:
            qs = qs.filter(branch=scope.branch)
        if not scope.can(caps.INVITE_USERS):
            qs = qs.filter(user=self.request.user)
        return qs

    def perform_update(self, serializer):
        scope = resolve_scope(self.request)
        if not scope.can(caps.INVITE_USERS):
            self.permission_denied(self.request, message="Not permitted to change roles.")
        previous = s.MembershipSerializer(serializer.instance).data
        membership = serializer.save()
        audit.record_from_scope(
            scope,
            action="membership.updated",
            obj=membership,
            previous_value={"role": previous["role"], "branch": previous["branch"]},
            new_value={"role": membership.role, "branch": str(membership.branch_id or "")},
        )

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        """19.1 -- immediate access loss, history retained."""
        scope = resolve_scope(request)
        if not scope.can(caps.INVITE_USERS):
            return Response({"detail": "Not permitted."}, status=status.HTTP_403_FORBIDDEN)
        membership = self.get_object()
        membership.is_active = False
        membership.deactivated_at = timezone.now()
        membership.save(update_fields=["is_active", "deactivated_at", "updated_at"])
        audit.record_from_scope(
            scope, action="membership.deactivated", obj=membership, new_value={"is_active": False}
        )
        return Response(s.MembershipSerializer(membership).data)
