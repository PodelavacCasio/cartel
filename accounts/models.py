"""
User profile and global roles.

We keep Django's built-in ``User`` model for authentication and attach a
``Profile`` (one-to-one) that stores the organization-wide role and contact
details. Project-level roles live on ``core.Membership``.
"""
from django.conf import settings
from django.db import models


class Profile(models.Model):
    """Organization-wide information attached to a Django ``User``."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Administrátor"
        MANAGER = "manager", "Manažer"
        MEMBER = "member", "Člen"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    organization = models.ForeignKey(
        "core.Organization",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="members",
        verbose_name="Firma",
        help_text="Firma (mandant), do které uživatel patří. Prázdné = provozovatel.",
    )
    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.MEMBER,
        verbose_name="Role",
    )
    job_title = models.CharField("Pracovní pozice", max_length=120, blank=True)
    phone = models.CharField("Telefon", max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Profil"
        verbose_name_plural = "Profily"
        ordering = ["user__username"]

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.get_role_display()})"

    # --- Permission helpers --------------------------------------------------
    @property
    def is_operator(self):
        """Platform operator (provozovatel) — sees every tenant.

        Bound to the Django superuser flag rather than a tenant role, since the
        operator stands above all organizations.
        """
        return self.user.is_superuser

    @property
    def is_admin(self):
        return self.role == self.Role.ADMIN or self.user.is_superuser

    @property
    def is_manager(self):
        return self.role == self.Role.MANAGER

    @property
    def can_manage_clients(self):
        """Admins and managers maintain the client register."""
        return self.is_admin or self.is_manager

    @property
    def can_manage_projects(self):
        """Admins and managers create projects and assign members."""
        return self.is_admin or self.is_manager
