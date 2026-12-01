from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.professionals import views

router = DefaultRouter()
router.register("availability-rules", views.AvailabilityRuleViewSet, basename="availability-rule")
router.register(
    "availability-exceptions",
    views.AvailabilityExceptionViewSet,
    basename="availability-exception",
)
router.register("blocked-periods", views.BlockedPeriodViewSet, basename="blocked-period")
router.register("qualifications", views.ProfessionalServiceViewSet, basename="qualification")
router.register(
    "assignment-decisions", views.AssignmentDecisionViewSet, basename="assignment-decision"
)
router.register("", views.ProfessionalViewSet, basename="professional")

urlpatterns = [path("", include(router.urls))]
