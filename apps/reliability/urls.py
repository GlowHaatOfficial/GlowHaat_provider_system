from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.reliability import views

router = DefaultRouter()
router.register("penalty-points", views.PenaltyPointViewSet, basename="penalty-point")
router.register("snapshots", views.VendorScoreSnapshotViewSet, basename="score-snapshot")

urlpatterns = [
    path("me", views.VendorClassificationView.as_view(), name="vendor-classification"),
    path("", include(router.urls)),
]
