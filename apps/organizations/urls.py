from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.organizations import views

router = DefaultRouter()
router.register("branches", views.BranchViewSet, basename="branch")
router.register("documents", views.VerificationDocumentViewSet, basename="document")
router.register(
    "settlement-accounts", views.SettlementAccountViewSet, basename="settlement-account"
)
router.register("restrictions", views.RestrictionViewSet, basename="restriction")
router.register("", views.OrganizationViewSet, basename="organization")

urlpatterns = [path("", include(router.urls))]
