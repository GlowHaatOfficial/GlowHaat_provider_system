from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.payments import views

router = DefaultRouter()
router.register("methods", views.PaymentMethodViewSet, basename="payment-method")
router.register(
    "commission-invoices", views.CommissionInvoiceViewSet, basename="commission-invoice"
)
router.register("settlements", views.SettlementViewSet, basename="settlement")
router.register("adjustments", views.FinancialAdjustmentViewSet, basename="adjustment")
router.register("", views.PaymentViewSet, basename="payment")

urlpatterns = [path("", include(router.urls))]
