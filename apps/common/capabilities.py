"""Role capability matrix from handover doc 5.1 and 5.2.

Two layers:

* ``BASE_CAPABILITIES`` -- what a role always has.
* ``GRANTABLE_CAPABILITIES`` -- what a role may additionally be granted through
  controlled permission customization (``Membership.custom_permissions``).

Anything outside both sets is non-delegable: branch scope and the Professional
hard restrictions (5.2) can never be widened by customization.
"""

from __future__ import annotations

from apps.common.enums import Role

# Capability keys
ALL_BRANCH_DASHBOARD = "all_branch_dashboard"
MANAGE_BRANCHES = "manage_branches"
MANAGE_SERVICES = "manage_services"
MANAGE_PROFESSIONALS = "manage_professionals"
MANAGE_SCHEDULES = "manage_schedules"
CREATE_OFFPLATFORM_APPOINTMENT = "create_offplatform_appointment"
MANAGE_BOOKINGS = "manage_bookings"
APPROVE_OVERRIDE = "approve_override"
RECORD_ARRIVAL = "record_arrival"
EXECUTE_SERVICE = "execute_service"
CONFIRM_CASH = "confirm_cash"
VIEW_ORG_FINANCIALS = "view_org_financials"
VIEW_BRANCH_FINANCIALS = "view_branch_financials"
VIEW_BOOKING_PAYMENT_STATUS = "view_booking_payment_status"
INVITE_USERS = "invite_users"
VIEW_RELIABILITY = "view_reliability"
VIEW_CUSTOMER_RECORDS = "view_customer_records"
EXPORT_REPORTS = "export_reports"

ALL_CAPABILITIES = frozenset(
    {
        ALL_BRANCH_DASHBOARD,
        MANAGE_BRANCHES,
        MANAGE_SERVICES,
        MANAGE_PROFESSIONALS,
        MANAGE_SCHEDULES,
        CREATE_OFFPLATFORM_APPOINTMENT,
        MANAGE_BOOKINGS,
        APPROVE_OVERRIDE,
        RECORD_ARRIVAL,
        EXECUTE_SERVICE,
        CONFIRM_CASH,
        VIEW_ORG_FINANCIALS,
        VIEW_BRANCH_FINANCIALS,
        VIEW_BOOKING_PAYMENT_STATUS,
        INVITE_USERS,
        VIEW_RELIABILITY,
        VIEW_CUSTOMER_RECORDS,
        EXPORT_REPORTS,
    }
)

_OWNER = frozenset(
    {
        ALL_BRANCH_DASHBOARD,
        MANAGE_BRANCHES,
        MANAGE_SERVICES,
        MANAGE_PROFESSIONALS,
        MANAGE_SCHEDULES,
        CREATE_OFFPLATFORM_APPOINTMENT,
        MANAGE_BOOKINGS,
        APPROVE_OVERRIDE,
        RECORD_ARRIVAL,
        VIEW_ORG_FINANCIALS,
        VIEW_BRANCH_FINANCIALS,
        VIEW_BOOKING_PAYMENT_STATUS,
        INVITE_USERS,
        VIEW_RELIABILITY,
        VIEW_CUSTOMER_RECORDS,
        EXPORT_REPORTS,
    }
)

BASE_CAPABILITIES: dict[str, frozenset[str]] = {
    Role.OWNER: _OWNER,
    Role.CENTRAL_MANAGEMENT: _OWNER,
    Role.BRANCH_MANAGER: frozenset(
        {
            MANAGE_PROFESSIONALS,
            MANAGE_SCHEDULES,
            CREATE_OFFPLATFORM_APPOINTMENT,
            MANAGE_BOOKINGS,
            APPROVE_OVERRIDE,
            RECORD_ARRIVAL,
            VIEW_BRANCH_FINANCIALS,
            VIEW_BOOKING_PAYMENT_STATUS,
            INVITE_USERS,
            VIEW_RELIABILITY,
            VIEW_CUSTOMER_RECORDS,
            EXPORT_REPORTS,
        }
    ),
    Role.RECEPTIONIST: frozenset(
        {
            MANAGE_SCHEDULES,
            CREATE_OFFPLATFORM_APPOINTMENT,
            MANAGE_BOOKINGS,
            RECORD_ARRIVAL,
            CONFIRM_CASH,
            VIEW_BOOKING_PAYMENT_STATUS,
            INVITE_USERS,
            VIEW_CUSTOMER_RECORDS,
        }
    ),
    # 5.2 Professional hard restrictions: assigned work only.
    Role.PROFESSIONAL: frozenset({EXECUTE_SERVICE, VIEW_BOOKING_PAYMENT_STATUS}),
    Role.INDEPENDENT: frozenset(
        {
            MANAGE_SERVICES,
            MANAGE_PROFESSIONALS,
            MANAGE_SCHEDULES,
            CREATE_OFFPLATFORM_APPOINTMENT,
            MANAGE_BOOKINGS,
            APPROVE_OVERRIDE,
            RECORD_ARRIVAL,
            EXECUTE_SERVICE,
            CONFIRM_CASH,
            VIEW_ORG_FINANCIALS,
            VIEW_BRANCH_FINANCIALS,
            VIEW_BOOKING_PAYMENT_STATUS,
            INVITE_USERS,
            VIEW_RELIABILITY,
            VIEW_CUSTOMER_RECORDS,
            EXPORT_REPORTS,
        }
    ),
}

#: "If granted" cells in the 5.1 matrix.
GRANTABLE_CAPABILITIES: dict[str, frozenset[str]] = {
    Role.OWNER: frozenset({CONFIRM_CASH, EXECUTE_SERVICE}),
    Role.CENTRAL_MANAGEMENT: frozenset({CONFIRM_CASH, EXECUTE_SERVICE}),
    Role.BRANCH_MANAGER: frozenset({MANAGE_SERVICES, CONFIRM_CASH, EXECUTE_SERVICE}),
    Role.RECEPTIONIST: frozenset({MANAGE_SERVICES}),
    Role.PROFESSIONAL: frozenset(),  # non-delegable
    Role.INDEPENDENT: frozenset(),
}

#: Roles each role may invite (5.3).
INVITABLE_ROLES: dict[str, frozenset[str]] = {
    Role.OWNER: frozenset(
        {
            Role.CENTRAL_MANAGEMENT,
            Role.BRANCH_MANAGER,
            Role.RECEPTIONIST,
            Role.PROFESSIONAL,
        }
    ),
    Role.CENTRAL_MANAGEMENT: frozenset({Role.BRANCH_MANAGER, Role.RECEPTIONIST, Role.PROFESSIONAL}),
    Role.BRANCH_MANAGER: frozenset({Role.RECEPTIONIST, Role.PROFESSIONAL}),
    Role.RECEPTIONIST: frozenset({Role.PROFESSIONAL}),
    Role.PROFESSIONAL: frozenset(),
    Role.INDEPENDENT: frozenset({Role.RECEPTIONIST, Role.PROFESSIONAL}),
}


def capabilities_for(role: str, granted: list[str] | None = None) -> frozenset[str]:
    """Effective capabilities for a role plus validated customizations."""
    base = BASE_CAPABILITIES.get(role, frozenset())
    allowed_extra = GRANTABLE_CAPABILITIES.get(role, frozenset())
    extra = {cap for cap in (granted or []) if cap in allowed_extra}
    return frozenset(base | extra)


def is_grantable(role: str, capability: str) -> bool:
    return capability in GRANTABLE_CAPABILITIES.get(role, frozenset())
