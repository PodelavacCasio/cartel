from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"
    verbose_name = "Účty a uživatelé"

    def ready(self):
        # Connect signal handlers (auto-create Profile for every User).
        from . import signals  # noqa: F401
