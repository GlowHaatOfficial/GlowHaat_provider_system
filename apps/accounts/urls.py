from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView, TokenVerifyView

from apps.accounts import views

router = DefaultRouter()
router.register("invitations", views.InvitationViewSet, basename="invitation")
router.register("memberships", views.MembershipViewSet, basename="membership")

urlpatterns = [
    path("login", views.LoginView.as_view(), name="login"),
    path("token/refresh", TokenRefreshView.as_view(), name="token-refresh"),
    path("token/verify", TokenVerifyView.as_view(), name="token-verify"),
    path("otp/request", views.OtpRequestView.as_view(), name="otp-request"),
    path("otp/verify", views.OtpVerifyView.as_view(), name="otp-verify"),
    path("me", views.MeView.as_view(), name="me"),
    path("pin", views.SetPinView.as_view(), name="set-pin"),
    path(
        "invitations/accept",
        views.InvitationAcceptView.as_view(),
        name="invitation-accept",
    ),
    path("", include(router.urls)),
]
