"""Shared fixtures: an activated vendor with one branch, staff and availability."""

from __future__ import annotations

from datetime import datetime, time, timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Membership, User
from apps.bookings.models import Customer
from apps.catalog.models import MasterService, MasterServiceCategory, VendorService
from apps.common.enums import (
    BranchStatus,
    CollectedBy,
    OnboardingStatus,
    PaymentMethod,
    Role,
    ServiceApprovalStatus,
    VendorType,
)
from apps.common.models import PlatformConfig
from apps.common.scoping import RequestScope
from apps.organizations.models import Branch, VendorOrganization
from apps.payments.models import PaymentMethodConfig
from apps.professionals.models import (
    AvailabilityRule,
    Professional,
    ProfessionalService,
    Weekday,
)


@pytest.fixture
def config(db) -> PlatformConfig:
    return PlatformConfig.load()


@pytest.fixture
def cash_method(db) -> PaymentMethodConfig:
    return PaymentMethodConfig.objects.create(
        method=PaymentMethod.CASH,
        label="Cash",
        collected_by=CollectedBy.VENDOR_DIRECT,
    )


@pytest.fixture
def organization(db) -> VendorOrganization:
    return VendorOrganization.objects.create(
        legal_name="Test Salon",
        vendor_type=VendorType.BUSINESS,
        onboarding_status=OnboardingStatus.ACTIVATED,
        activated_at=timezone.now(),
        contact_phone="01700000000",
    )


@pytest.fixture
def branch(organization) -> Branch:
    return Branch.objects.create(
        organization=organization,
        name="Main",
        status=BranchStatus.ACTIVE,
        is_primary=True,
        city="Dhaka",
        approved_at=timezone.now(),
    )


@pytest.fixture
def second_branch(organization) -> Branch:
    return Branch.objects.create(
        organization=organization,
        name="Uttara",
        status=BranchStatus.ACTIVE,
        city="Dhaka",
        approved_at=timezone.now(),
    )


def _user(email: str, name: str) -> User:
    user = User.objects.create_user(email=email, full_name=name, password="pass-12345")
    user.email_verified = True
    user.save(update_fields=["email_verified"])
    return user


@pytest.fixture
def owner(organization) -> User:
    user = _user("owner@test.local", "Owner")
    Membership.objects.create(user=user, organization=organization, role=Role.OWNER)
    return user


@pytest.fixture
def receptionist(organization, branch) -> User:
    user = _user("reception@test.local", "Reception")
    Membership.objects.create(
        user=user, organization=organization, branch=branch, role=Role.RECEPTIONIST
    )
    return user


@pytest.fixture
def pro_user(organization, branch) -> User:
    user = _user("pro@test.local", "Pro One")
    Membership.objects.create(
        user=user, organization=organization, branch=branch, role=Role.PROFESSIONAL
    )
    return user


@pytest.fixture
def pro_user_two(organization, branch) -> User:
    user = _user("pro2@test.local", "Pro Two")
    Membership.objects.create(
        user=user, organization=organization, branch=branch, role=Role.PROFESSIONAL
    )
    return user


@pytest.fixture
def glowhaat_staff(db) -> User:
    user = _user("admin@glowhaat.test", "GlowHaat Admin")
    user.is_glowhaat_staff = True
    user.save(update_fields=["is_glowhaat_staff"])
    return user


@pytest.fixture
def vendor_service(organization, branch) -> VendorService:
    category = MasterServiceCategory.objects.create(name="Hair")
    master = MasterService.objects.create(
        category=category, name="Haircut", default_duration_minutes=60
    )
    service = VendorService.objects.create(
        organization=organization,
        master_service=master,
        name="Haircut",
        base_price=1000,
        expected_duration_minutes=60,
        approval_status=ServiceApprovalStatus.MASTER,
    )
    service.branches.add(branch)
    return service


def _with_availability(professional: Professional) -> Professional:
    for weekday in Weekday.values:
        AvailabilityRule.objects.create(
            professional=professional,
            weekday=weekday,
            start_time=time(9, 0),
            end_time=time(21, 0),
        )
    return professional


@pytest.fixture
def professional(organization, branch, pro_user, vendor_service) -> Professional:
    person = Professional.objects.create(
        organization=organization, branch=branch, user=pro_user, display_name="Pro One"
    )
    ProfessionalService.objects.create(professional=person, vendor_service=vendor_service)
    return _with_availability(person)


@pytest.fixture
def professional_two(organization, branch, pro_user_two, vendor_service) -> Professional:
    person = Professional.objects.create(
        organization=organization, branch=branch, user=pro_user_two, display_name="Pro Two"
    )
    ProfessionalService.objects.create(professional=person, vendor_service=vendor_service)
    return _with_availability(person)


@pytest.fixture
def customer(db) -> Customer:
    return Customer.objects.create(
        platform_customer_id="cust-1", full_name="Ayesha", phone="01800000000"
    )


@pytest.fixture
def review_required_customer(db) -> Customer:
    return Customer.objects.create(
        platform_customer_id="cust-2",
        full_name="Rina",
        phone="01800000001",
        advance_payment_required=True,
    )


@pytest.fixture
def slot() -> datetime:
    """Tomorrow at 11:00 local time, inside every fixture's availability."""
    tomorrow = timezone.localtime() + timedelta(days=1)
    return timezone.make_aware(
        datetime.combine(tomorrow.date(), time(11, 0)), timezone.get_current_timezone()
    )


def make_scope(user: User, branch: Branch | None = None) -> RequestScope:
    """A RequestScope without going through HTTP, for service-level tests."""
    membership = Membership.objects.active().filter(user=user).first()
    assert membership is not None, "fixture user has no membership"
    target = branch if branch is not None else membership.branch
    return RequestScope(
        membership=membership,
        organization=membership.organization,
        branch=target,
        all_branches=target is None,
        capabilities=membership.capabilities(),
    )


@pytest.fixture
def scope_factory():
    return make_scope


@pytest.fixture
def api() -> APIClient:
    return APIClient()


@pytest.fixture
def auth_api(api):
    def _login(user: User, branch: Branch | None = None) -> APIClient:
        api.force_authenticate(user=user)
        if branch is not None:
            api.credentials(HTTP_X_BRANCH_ID=str(branch.id))
        return api

    return _login
