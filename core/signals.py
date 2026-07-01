"""Auto-provision a board for every new project, and text assignees on new tasks."""
from django.db.models.signals import post_save
from django.dispatch import receiver

from . import notifications
from .models import Board, Project, Task


@receiver(post_save, sender=Project)
def create_project_board(sender, instance, created, **kwargs):
    if created and not hasattr(instance, "board"):
        board = Board.objects.create(project=instance)
        board.create_default_columns()


@receiver(post_save, sender=Task)
def notify_new_task(sender, instance, created, **kwargs):
    if created:
        notifications.notify_task_assigned(instance)
