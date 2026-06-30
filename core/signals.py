"""Auto-provision a board (with default columns) for every new project."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Board, Project


@receiver(post_save, sender=Project)
def create_project_board(sender, instance, created, **kwargs):
    if created and not hasattr(instance, "board"):
        board = Board.objects.create(project=instance)
        board.create_default_columns()
