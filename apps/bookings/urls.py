from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.bookings import views

router = DefaultRouter()
router.register("services", views.BookingServiceViewSet, basename="booking-service")
router.register("addons", views.AdditionalServiceRequestViewSet, basename="addon-request")
router.register("customers", views.CustomerViewSet, basename="customer")
router.register("", views.BookingViewSet, basename="booking")

urlpatterns = [path("", include(router.urls))]
