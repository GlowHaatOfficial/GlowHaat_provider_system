from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.catalog import views

router = DefaultRouter()
router.register("master-categories", views.MasterCategoryViewSet, basename="master-category")
router.register("master-services", views.MasterServiceViewSet, basename="master-service")
router.register("services", views.VendorServiceViewSet, basename="vendor-service")
router.register("price-overrides", views.ServicePriceOverrideViewSet, basename="price-override")
router.register("offers", views.OfferViewSet, basename="offer")

urlpatterns = [path("", include(router.urls))]
