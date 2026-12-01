"""Seed the rows the product needs before anyone can log in.

    python manage.py seed_reference_data            # config + methods + catalogue
    python manage.py seed_reference_data --demo     # also a demo vendor + users

The demo data is development-only convenience; it creates a salon with one
branch, an owner, a receptionist and two professionals with availability, so
the booking and execution flows can be exercised end to end.
"""

from __future__ import annotations

from datetime import time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Membership, User
from apps.bookings.models import Customer
from apps.catalog.models import MasterService, MasterServiceCategory, VendorService
from apps.common.enums import (
    BranchStatus,
    CollectedBy,
    DocumentStatus,
    DocumentType,
    OnboardingStatus,
    PaymentMethod,
    Role,
    ServiceApprovalStatus,
    VendorType,
)
from apps.common.models import PlatformConfig
from apps.organizations.models import (
    Branch,
    SettlementAccount,
    VendorOrganization,
    VerificationDocument,
)
from apps.payments.models import PaymentMethodConfig
from apps.professionals.models import (
    AvailabilityRule,
    Professional,
    ProfessionalService,
    Weekday,
)

MASTER_CATALOGUE = {
    "Hair": [
        ("Haircut - Women", "মহিলাদের চুল কাটা", 45),
        ("Haircut - Men", "পুরুষদের চুল কাটা", 30),
        ("Hair Colour", "হেয়ার কালার", 120),
        ("Hair Spa", "হেয়ার স্পা", 60),
    ],
    "Skin": [
        ("Facial - Basic", "বেসিক ফেসিয়াল", 45),
        ("Facial - Gold", "গোল্ড ফেসিয়াল", 75),
        ("Clean-up", "ক্লিন-আপ", 30),
    ],
    "Bridal": [
        ("Bridal Makeup", "ব্রাইডাল মেকআপ", 180),
        ("Party Makeup", "পার্টি মেকআপ", 90),
    ],
    "Grooming": [
        ("Manicure", "ম্যানিকিউর", 40),
        ("Pedicure", "পেডিকিউর", 50),
        ("Threading", "থ্রেডিং", 15),
    ],
}

PAYMENT_METHODS = [
    (PaymentMethod.CASH, "Cash", "নগদ", CollectedBy.VENDOR_DIRECT, False),
    (PaymentMethod.MFS, "bKash / Nagad", "বিকাশ / নগদ", CollectedBy.GLOWHAAT, True),
    (PaymentMethod.CARD, "Card", "কার্ড", CollectedBy.GLOWHAAT, True),
    (PaymentMethod.BANK, "Bank transfer", "ব্যাংক ট্রান্সফার", CollectedBy.GLOWHAAT, True),
]


class Command(BaseCommand):
    help = "Seed platform configuration, payment methods, master catalogue and optional demo data."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Also create a demo vendor.")

    @transaction.atomic
    def handle(self, *args, **options):
        config = PlatformConfig.load()
        self.stdout.write(
            self.style.SUCCESS(f"Platform config ready (commission {config.commission_percent}%)")
        )

        for order, (method, label, label_bn, collected_by, online) in enumerate(PAYMENT_METHODS):
            PaymentMethodConfig.objects.update_or_create(
                method=method,
                defaults={
                    "label": label,
                    "label_bn": label_bn,
                    "collected_by": collected_by,
                    "requires_online_verification": online,
                    "display_order": order,
                    "is_enabled": True,
                },
            )
        self.stdout.write(self.style.SUCCESS(f"{len(PAYMENT_METHODS)} payment methods enabled"))

        services_created = 0
        for order, (category_name, services) in enumerate(MASTER_CATALOGUE.items()):
            category, _ = MasterServiceCategory.objects.update_or_create(
                name=category_name, defaults={"display_order": order}
            )
            for name, name_bn, duration in services:
                _, created = MasterService.objects.update_or_create(
                    category=category,
                    name=name,
                    defaults={"name_bn": name_bn, "default_duration_minutes": duration},
                )
                services_created += int(created)
        self.stdout.write(
            self.style.SUCCESS(f"Master catalogue ready ({services_created} new services)")
        )

        if options["demo"]:
            self.seed_demo()

    def seed_demo(self) -> None:
        organization, _ = VendorOrganization.objects.update_or_create(
            legal_name="Glow Studio Dhanmondi",
            defaults={
                "display_name": "Glow Studio",
                "vendor_type": VendorType.BUSINESS,
                "contact_phone": "01711111111",
                "contact_email": "owner@glowstudio.test",
                "trade_licence_number": "TRAD-DHK-998877",
                "owner_nid_number": "1990123456789",
                "onboarding_status": OnboardingStatus.ACTIVATED,
                "activated_at": timezone.now(),
                "waiver_eligible": True,
                "waiver_starts_on": timezone.localdate(),
                "waiver_ends_on": timezone.localdate() + timedelta(days=60),
            },
        )
        branch, _ = Branch.objects.update_or_create(
            organization=organization,
            name="Dhanmondi 27",
            defaults={
                "status": BranchStatus.ACTIVE,
                "is_primary": True,
                "address_line": "House 12, Road 27",
                "area": "Dhanmondi",
                "city": "Dhaka",
                "phone": "01711111111",
                "approved_at": timezone.now(),
                "operating_hours": {
                    "sat": [["10:00", "20:00"]],
                    "sun": [["10:00", "20:00"]],
                    "mon": [["10:00", "20:00"]],
                    "tue": [["10:00", "20:00"]],
                    "wed": [["10:00", "20:00"]],
                    "thu": [["10:00", "20:00"]],
                },
            },
        )
        for document_type in (
            DocumentType.OWNER_NID,
            DocumentType.TRADE_LICENCE,
            DocumentType.AGREEMENT,
            DocumentType.SETTLEMENT_ACCOUNT,
        ):
            VerificationDocument.objects.update_or_create(
                organization=organization,
                document_type=document_type,
                defaults={
                    "status": DocumentStatus.APPROVED,
                    "file": "organizations/documents/demo.pdf",
                },
            )
        SettlementAccount.objects.update_or_create(
            organization=organization,
            account_name="Glow Studio Ltd",
            defaults={
                "account_type": SettlementAccount.AccountType.BANK,
                "account_number": "1234567890123",
                "bank_name": "Demo Bank",
                "is_approved": True,
                "approved_at": timezone.now(),
            },
        )

        people = {
            "owner": ("owner@glowstudio.test", "Rafiq Owner", Role.OWNER, None),
            "reception": (
                "reception@glowstudio.test",
                "Nadia Reception",
                Role.RECEPTIONIST,
                branch,
            ),
            "pro1": ("shilpi@glowstudio.test", "Shilpi Akter", Role.PROFESSIONAL, branch),
            "pro2": ("tania@glowstudio.test", "Tania Rahman", Role.PROFESSIONAL, branch),
        }
        users: dict[str, User] = {}
        for key, (email, name, role, scope_branch) in people.items():
            user, created = User.objects.get_or_create(
                email=email,
                defaults={"full_name": name, "email_verified": True},
            )
            if created:
                user.set_password("demo-pass-12345")
                user.set_pin("123456")
                user.save()
            Membership.objects.update_or_create(
                user=user,
                organization=organization,
                branch=scope_branch,
                role=role,
                defaults={"is_active": True},
            )
            users[key] = user
        organization.primary_owner = users["owner"]
        organization.save(update_fields=["primary_owner"])

        vendor_services = []
        for master in MasterService.objects.filter(
            name__in=["Haircut - Women", "Facial - Gold", "Threading"]
        ):
            service, _ = VendorService.objects.update_or_create(
                organization=organization,
                master_service=master,
                defaults={
                    "name": master.name,
                    "name_bn": master.name_bn,
                    "base_price": 1200 if "Facial" in master.name else 600,
                    "expected_duration_minutes": master.default_duration_minutes,
                    "approval_status": ServiceApprovalStatus.MASTER,
                },
            )
            service.branches.add(branch)
            vendor_services.append(service)

        for key, display in (("pro1", "Shilpi Akter"), ("pro2", "Tania Rahman")):
            professional, _ = Professional.objects.update_or_create(
                organization=organization,
                branch=branch,
                display_name=display,
                defaults={
                    "user": users[key],
                    "specialization": "Hair & skin",
                    "experience_years": 4,
                },
            )
            for service in vendor_services:
                ProfessionalService.objects.update_or_create(
                    professional=professional,
                    vendor_service=service,
                    defaults={"is_qualified": True},
                )
            for weekday in [
                Weekday.SATURDAY,
                Weekday.SUNDAY,
                Weekday.MONDAY,
                Weekday.TUESDAY,
                Weekday.WEDNESDAY,
                Weekday.THURSDAY,
            ]:
                AvailabilityRule.objects.update_or_create(
                    professional=professional,
                    weekday=weekday,
                    start_time=time(10, 0),
                    defaults={"end_time": time(20, 0), "is_active": True},
                )

        Customer.objects.get_or_create(
            platform_customer_id="demo-customer-1",
            defaults={
                "full_name": "Ayesha Siddika",
                "phone": "01822222222",
                "email": "ayesha@example.test",
            },
        )
        Customer.objects.get_or_create(
            organization=organization,
            phone="01933333333",
            defaults={"full_name": "Walk-in Rima", "gender": Customer.Gender.FEMALE, "age": 28},
        )

        self.stdout.write(self.style.SUCCESS("Demo vendor seeded:"))
        self.stdout.write(
            "  owner@glowstudio.test / reception@glowstudio.test / shilpi@glowstudio.test"
        )
        self.stdout.write("  password: demo-pass-12345   PIN: 123456")
