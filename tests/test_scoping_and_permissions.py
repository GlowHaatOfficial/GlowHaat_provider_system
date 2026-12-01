"""Role capabilities, branch isolation and API-level permission boundaries."""

from __future__ import annotations

import pytest

from apps.accounts.models import Membership
from apps.bookings import services as booking_services
from apps.common import capabilities as caps
from apps.common.enums import Role
from tests.conftest import make_scope

pytestmark = pytest.mark.django_db


def test_capability_matrix_matches_5_1():
    assert caps.capabilities_for(Role.OWNER) >= {
        caps.ALL_BRANCH_DASHBOARD,
        caps.MANAGE_BOOKINGS,
        caps.VIEW_ORG_FINANCIALS,
    }
    # 5.2 -- professionals are limited to executing their assigned services.
    professional = caps.capabilities_for(Role.PROFESSIONAL)
    assert professional == {caps.EXECUTE_SERVICE, caps.VIEW_BOOKING_PAYMENT_STATUS}
    assert caps.MANAGE_BOOKINGS not in professional
    assert caps.CONFIRM_CASH not in professional
    assert caps.MANAGE_SCHEDULES not in professional
    assert caps.ALL_BRANCH_DASHBOARD not in caps.capabilities_for(Role.BRANCH_MANAGER)


def test_professional_restrictions_are_non_delegable():
    granted = caps.capabilities_for(
        Role.PROFESSIONAL, [caps.MANAGE_BOOKINGS, caps.CONFIRM_CASH, caps.MANAGE_SCHEDULES]
    )
    assert granted == {caps.EXECUTE_SERVICE, caps.VIEW_BOOKING_PAYMENT_STATUS}


def test_receptionist_may_be_granted_service_management_only():
    granted = caps.capabilities_for(
        Role.RECEPTIONIST, [caps.MANAGE_SERVICES, caps.VIEW_ORG_FINANCIALS]
    )
    assert caps.MANAGE_SERVICES in granted
    assert caps.VIEW_ORG_FINANCIALS not in granted


def test_invitation_authority_follows_5_3(organization, branch, receptionist):
    membership = Membership.objects.get(user=receptionist)
    assert membership.may_invite(Role.PROFESSIONAL) is True
    assert membership.may_invite(Role.BRANCH_MANAGER) is False
    assert membership.may_invite(Role.OWNER) is False


def test_branch_manager_cannot_read_another_branch(
    auth_api,
    organization,
    branch,
    second_branch,
    customer,
    vendor_service,
    professional,
    receptionist,
    slot,
):
    scope = make_scope(receptionist, branch)
    booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[booking_services.LineRequest(vendor_service=vendor_service, start=slot)],
    )

    from apps.accounts.models import User

    manager = User.objects.create_user(
        email="manager@test.local", full_name="Uttara Manager", password="pass-12345"
    )
    Membership.objects.create(
        user=manager, organization=organization, branch=second_branch, role=Role.BRANCH_MANAGER
    )

    client = auth_api(manager, second_branch)
    response = client.get("/api/v1/bookings/")
    assert response.status_code == 200
    assert response.json()["count"] == 0

    # Asking for the other branch explicitly is refused, not silently widened.
    forced = client.get(f"/api/v1/bookings/?branch={branch.id}")
    assert forced.status_code == 403


def test_branch_scoped_role_cannot_request_all_branches(auth_api, receptionist, branch):
    client = auth_api(receptionist, branch)
    response = client.get("/api/v1/bookings/?branch=all")
    assert response.status_code == 403


def test_owner_can_use_the_all_branch_view(auth_api, owner, organization, branch, second_branch):
    client = auth_api(owner)
    response = client.get("/api/v1/bookings/")
    assert response.status_code == 200


def test_professional_sees_only_assigned_bookings(
    auth_api,
    receptionist,
    branch,
    customer,
    vendor_service,
    professional,
    professional_two,
    pro_user_two,
    slot,
):
    scope = make_scope(receptionist, branch)
    booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[
            booking_services.LineRequest(
                vendor_service=vendor_service, start=slot, professional=professional
            )
        ],
    )
    client = auth_api(pro_user_two, branch)
    response = client.get("/api/v1/bookings/")
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_professional_cannot_edit_availability(auth_api, pro_user, branch, professional):
    client = auth_api(pro_user, branch)
    response = client.post(
        "/api/v1/professionals/blocked-periods/",
        {
            "professional": str(professional.id),
            "starts_at": "2030-01-01T10:00:00Z",
            "ends_at": "2030-01-01T11:00:00Z",
        },
        format="json",
    )
    assert response.status_code == 403  # PRO-03


def test_professional_cannot_confirm_cash(auth_api, pro_user, branch, cash_method):
    client = auth_api(pro_user, branch)
    response = client.post(
        "/api/v1/payments/cash/",
        {"booking": "00000000-0000-0000-0000-000000000000", "amount": "100.00"},
        format="json",
    )
    assert response.status_code in {403, 404}


def test_exact_reliability_score_is_glowhaat_only(auth_api, owner, organization, branch):
    client = auth_api(owner)
    assert client.get("/api/v1/reliability/snapshots/").status_code == 403
    classification = client.get("/api/v1/reliability/me")
    assert classification.status_code == 200
    body = classification.json()
    assert "classification" in body
    assert "score" not in body  # 14.2


def test_customer_contact_is_masked_for_professionals(
    receptionist, branch, customer, vendor_service, professional, pro_user, slot
):
    from apps.bookings.serializers import CustomerSerializer

    scope = make_scope(receptionist, branch)
    booking_services.create_booking(
        scope=scope,
        customer=customer,
        lines=[booking_services.LineRequest(vendor_service=vendor_service, start=slot)],
    )
    pro_scope = make_scope(pro_user, branch)
    data = CustomerSerializer(customer, context={"scope": pro_scope}).data
    assert data["phone"] == ""
    reception_data = CustomerSerializer(customer, context={"scope": scope}).data
    assert reception_data["phone"] == customer.phone


def test_user_without_membership_is_rejected(auth_api, glowhaat_staff):
    client = auth_api(glowhaat_staff)
    response = client.get("/api/v1/bookings/")
    assert response.status_code == 403
