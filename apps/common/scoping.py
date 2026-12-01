"""Organization / branch scope resolution.

Branch scope is a hard boundary (handover doc 4.1 ORG-04 and acceptance
criteria: "A Branch Manager cannot obtain another branch's data by changing a
URL, filter, cached state or invitation"). Every request therefore resolves a
single ``RequestScope`` once, and querysets are filtered through it rather than
through client-supplied filters.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.apps import apps
from rest_framework.exceptions import NotFound, PermissionDenied

from apps.common import capabilities as caps
from apps.common.enums import ORG_WIDE_ROLES

BRANCH_HEADER = "HTTP_X_BRANCH_ID"
ORG_HEADER = "HTTP_X_ORGANIZATION_ID"
ALL_BRANCHES = "all"


@dataclass(frozen=True)
class RequestScope:
    membership: object
    organization: object
    branch: object | None
    all_branches: bool
    capabilities: frozenset[str]

    @property
    def role(self) -> str:
        return self.membership.role

    def can(self, capability: str) -> bool:
        return capability in self.capabilities

    def branch_ids(self) -> list:
        if self.branch is not None:
            return [self.branch_id]
        return list(
            self.organization.branches.values_list("id", flat=True)  # type: ignore[attr-defined]
        )

    @property
    def branch_id(self):
        return None if self.branch is None else self.branch.id


def _requested_branch_id(request) -> str | None:
    """The branch this request asks for, from the header or the query string.

    When both are present they must agree: a client that sends one branch in
    the header and another in the URL is refused rather than silently served
    the header's branch (4.1 acceptance criteria).
    """
    header = request.META.get(BRANCH_HEADER)
    param = getattr(request, "query_params", {}).get("branch")
    values = {str(value).strip() for value in (header, param) if value not in (None, "")}
    if len(values) > 1:
        raise PermissionDenied("Conflicting branch scope in header and query string.")
    return values.pop() if values else None


def resolve_scope(request) -> RequestScope:
    """Resolve and cache the scope for this request."""
    cached = getattr(request, "_glowhaat_scope", None)
    if cached is not None:
        return cached

    Membership = apps.get_model("accounts", "Membership")

    memberships = (
        Membership.objects.active()
        .select_related("organization", "branch")
        .filter(user=request.user)
    )
    org_id = request.META.get(ORG_HEADER)
    if org_id:
        memberships = memberships.filter(organization_id=org_id)
    membership = memberships.first()
    if membership is None:
        raise PermissionDenied("No active vendor membership for this user.")

    requested = _requested_branch_id(request)
    organization = membership.organization
    branch = None
    all_branches = False

    if membership.role in ORG_WIDE_ROLES:
        if requested in (None, ALL_BRANCHES):
            if not membership.has_capability(caps.ALL_BRANCH_DASHBOARD):
                raise PermissionDenied("All-branch view is not permitted for this role.")
            all_branches = True
        else:
            branch = organization.branches.filter(id=requested).first()
            if branch is None:
                raise NotFound("Branch not found in this organization.")
    else:
        if membership.branch_id is None:
            raise PermissionDenied("This account has no branch assignment.")
        if requested not in (None, ALL_BRANCHES, str(membership.branch_id)):
            raise PermissionDenied("This account is limited to its assigned branch.")
        if requested == ALL_BRANCHES:
            raise PermissionDenied("All-branch view is limited to owner/central management.")
        branch = membership.branch

    scope = RequestScope(
        membership=membership,
        organization=organization,
        branch=branch,
        all_branches=all_branches,
        capabilities=membership.capabilities(),
    )
    request._glowhaat_scope = scope
    return scope


class ScopedQuerysetMixin:
    """Filter a queryset by the resolved organization/branch scope.

    Set ``organization_lookup`` / ``branch_lookup`` on the view. A ``None``
    branch lookup means the model is not branch-scoped.
    """

    organization_lookup: str | None = "organization"
    branch_lookup: str | None = "branch"

    @property
    def scope(self) -> RequestScope:
        return resolve_scope(self.request)

    def scope_queryset(self, queryset):
        scope = self.scope
        if self.organization_lookup:
            queryset = queryset.filter(**{self.organization_lookup: scope.organization})
        if self.branch_lookup and scope.branch is not None:
            queryset = queryset.filter(**{self.branch_lookup: scope.branch})
        return queryset

    def get_queryset(self):
        return self.scope_queryset(super().get_queryset())
