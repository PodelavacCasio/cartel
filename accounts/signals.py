"""Keep a ``Profile`` in sync with every ``User`` record."""
from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Profile


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def ensure_profile(sender, instance, created, **kwargs):
    """Create a profile the first time a user is saved.

    Superusers created via ``createsuperuser`` get the admin role so they can
    reach every part of the app immediately.
    """
    if created:
        role = Profile.Role.ADMIN if instance.is_superuser else Profile.Role.MEMBER
        Profile.objects.create(user=instance, role=role)
    elif not hasattr(instance, "profile"):
        Profile.objects.create(user=instance)
