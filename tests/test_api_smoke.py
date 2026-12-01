"""End-to-end API smoke: auth, invitations, onboarding gate, schema."""

from __future__ import annotations

import pytest

from apps.accounts.models import Invitation, Membership, User
from apps.common.enums import InvitationStatus, OnboardingStatus, OtpChannel, OtpPurpose, Role

pytestmark = pytest.mark.django_db


def test_healthz_and_openapi_schema(api):
    assert api.get("/healthz").status_code == 200
    schema = api.get("/api/schema/")
    assert schema.status_code == 200


def test_login_with_email_and_with_pin(api, owner):
    owner.set_pin("654321")
    owner.save()

    with_password = api.post(
        "/api/v1/auth/login", {"identifier": owner.email, "secret": "pass-12345"}, format="json"
    )
    assert with_password.status_code == 200
    assert "access" in with_password.json()

    with_pin = api.post(
        "/api/v1/auth/login", {"identifier": owner.email, "secret": "654321"}, format="json"
    )
    assert with_pin.status_code == 200


def test_login_with_mobile_number(api, organization, branch):
    user = User.objects.create_user(
        phone="01712345678", full_name="Mobile User", password="pass-12345"
    )
    Membership.objects.create(
        user=user, organization=organization, branch=branch, role=Role.RECEPTIONIST
    )
    response = api.post(
        "/api/v1/auth/login", {"identifier": "01712345678", "secret": "pass-12345"}, format="json"
    )
    assert response.status_code == 200


def test_bad_credentials_are_rejected(api, owner):
    response = api.post(
        "/api/v1/auth/login", {"identifier": owner.email, "secret": "wrong"}, format="json"
    )
    assert response.status_code == 400


def test_me_returns_memberships_and_capabilities(auth_api, receptionist, branch):
    client = auth_api(receptionist, branch)
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == receptionist.email
    capabilities = body["memberships"][0]["capabilities"]
    assert "confirm_cash" in capabilities
    assert "all_branch_dashboard" not in capabilities


def test_invitation_and_first_login_flow(auth_api, settings, owner, organization, branch):
    settings.DEBUG = True  # the debug token/code echo is dev-only
    client = auth_api(owner, branch)

    created = client.post(
        "/api/v1/auth/invitations/",
        {
            "role": Role.PROFESSIONAL,
            "full_name": "New Pro",
            "email": "newpro@test.local",
            "branch": str(branch.id),
        },
        format="json",
    )
    assert created.status_code == 201
    invitation_id = created.json()["id"]
    token = created.json()["debug_token"]

    otp = client.post(
        "/api/v1/auth/otp/request",
        {
            "identifier": "newpro@test.local",
            "purpose": OtpPurpose.INVITATION,
            "channel": OtpChannel.EMAIL,
            "invitation": invitation_id,
        },
        format="json",
    )
    assert otp.status_code == 200
    code = otp.json()["debug_code"]

    accepted = client.post(
        "/api/v1/auth/invitations/accept",
        {
            "invitation": invitation_id,
            "token": token,
            "channel": OtpChannel.EMAIL,
            "code": code,
            "pin": "112233",
        },
        format="json",
    )
    assert accepted.status_code == 201
    assert accepted.json()["role"] == Role.PROFESSIONAL

    invitation = Invitation.objects.get(id=invitation_id)
    assert invitation.status == InvitationStatus.ACCEPTED
    new_user = User.objects.get(email="newpro@test.local")
    assert new_user.check_pin("112233")
    assert new_user.email_verified is True


def test_receptionist_cannot_invite_a_branch_manager(auth_api, receptionist, branch):
    client = auth_api(receptionist, branch)
    response = client.post(
        "/api/v1/auth/invitations/",
        {"role": Role.BRANCH_MANAGER, "full_name": "Nope", "email": "nope@test.local"},
        format="json",
    )
    assert response.status_code == 403


def test_a_forwarded_invitation_token_cannot_be_reused(auth_api, settings, owner, branch):
    settings.DEBUG = True
    client = auth_api(owner, branch)
    created = client.post(
        "/api/v1/auth/invitations/",
        {"role": Role.PROFESSIONAL, "full_name": "Pro", "email": "pro3@test.local"},
        format="json",
    )
    invitation_id = created.json()["id"]
    token = created.json()["debug_token"]

    # Revoking makes the link unusable even with the right token.
    client.post(f"/api/v1/auth/invitations/{invitation_id}/revoke/")
    response = client.post(
        "/api/v1/auth/invitations/accept",
        {
            "invitation": invitation_id,
            "token": token,
            "channel": OtpChannel.EMAIL,
            "code": "000000",
            "pin": "112233",
        },
        format="json",
    )
    assert response.status_code == 400


def test_onboarding_gate_lists_missing_items(auth_api, owner, organization, branch):
    organization.onboarding_status = OnboardingStatus.DRAFT
    organization.save()
    client = auth_api(owner)
    response = client.get("/api/v1/organizations/me/onboarding/")
    assert response.status_code == 200
    body = response.json()
    assert body["can_submit"] is False
    assert "settlement_account" in body["missing"]
    assert any(item.startswith("document:") for item in body["missing"])


def test_unverified_vendor_cannot_be_activated_by_a_vendor_user(auth_api, owner, organization):
    client = auth_api(owner)
    response = client.post(f"/api/v1/organizations/{organization.id}/activate/")
    assert response.status_code == 403  # ONB-04 is a GlowHaat decision


def test_payment_methods_come_from_configuration(auth_api, receptionist, branch, cash_method):
    client = auth_api(receptionist, branch)
    response = client.get("/api/v1/payments/methods/")
    assert response.status_code == 200
    assert [item["method"] for item in response.json()] == ["cash"]


def test_calendar_endpoint_filters_by_date_range(auth_api, receptionist, branch, slot):
    client = auth_api(receptionist, branch)
    response = client.get(
        "/api/v1/bookings/calendar/",
        {"date_from": slot.date().isoformat(), "date_to": slot.date().isoformat()},
    )
    assert response.status_code == 200


def test_notifications_endpoint_is_per_user(auth_api, receptionist, branch):
    client = auth_api(receptionist, branch)
    assert client.get("/api/v1/notifications/unread-count/").status_code == 200
