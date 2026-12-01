from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from apps.accounts.models import Invitation, Membership, OtpCode, User, UserDevice


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("full_name",)
    list_display = ("full_name", "email", "phone", "is_active", "is_glowhaat_staff")
    list_filter = ("is_active", "is_staff", "is_glowhaat_staff", "language")
    search_fields = ("full_name", "email", "phone")
    readonly_fields = ("last_login", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("email", "phone", "password")}),
        ("Profile", {"fields": ("full_name", "language", "email_verified", "phone_verified")}),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "is_glowhaat_staff",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Dates", {"fields": ("last_login", "deactivated_at", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "phone", "full_name", "password1", "password2"),
            },
        ),
    )


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "organization", "branch", "role", "is_active")
    list_filter = ("role", "is_active")
    search_fields = ("user__full_name", "user__email", "organization__legal_name")
    autocomplete_fields = ("user",)


@admin.register(Invitation)
class InvitationAdmin(admin.ModelAdmin):
    list_display = ("full_name", "role", "organization", "branch", "status", "expires_at")
    list_filter = ("status", "role")
    search_fields = ("full_name", "email", "phone")


@admin.register(OtpCode)
class OtpCodeAdmin(admin.ModelAdmin):
    list_display = ("identifier", "purpose", "channel", "attempts", "expires_at", "consumed_at")
    list_filter = ("purpose", "channel")
    search_fields = ("identifier", "target_id")
    readonly_fields = [field.name for field in OtpCode._meta.fields]


@admin.register(UserDevice)
class UserDeviceAdmin(admin.ModelAdmin):
    list_display = ("user", "platform", "is_trusted", "last_seen_at")
    list_filter = ("platform", "is_trusted")
