from __future__ import annotations

from rest_framework import serializers

from apps.notifications.models import Notification, NotificationPreference


class NotificationSerializer(serializers.ModelSerializer):
    title = serializers.SerializerMethodField()
    body = serializers.SerializerMethodField()
    is_read = serializers.BooleanField(read_only=True)

    class Meta:
        model = Notification
        fields = (
            "id",
            "event",
            "title",
            "body",
            "payload",
            "priority",
            "booking",
            "branch",
            "channels",
            "sent_at",
            "read_at",
            "is_read",
        )
        read_only_fields = fields

    def _language(self) -> str:
        request = self.context.get("request")
        return getattr(getattr(request, "user", None), "language", "bn")

    def get_title(self, obj) -> str:
        return obj.text_for(self._language())[0]

    def get_body(self, obj) -> str:
        return obj.text_for(self._language())[1]


class NotificationPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationPreference
        fields = ("id", "push_enabled", "email_enabled", "muted_events")
