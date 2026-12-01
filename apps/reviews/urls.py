from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.reviews import views

router = DefaultRouter()
router.register("complaints", views.ComplaintViewSet, basename="complaint")
router.register("tickets", views.SupportTicketViewSet, basename="ticket")
router.register("", views.ReviewViewSet, basename="review")

urlpatterns = [path("", include(router.urls))]
