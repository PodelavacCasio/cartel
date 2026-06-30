from django.contrib import admin

from .models import (
    Board,
    Client,
    Column,
    Lead,
    Membership,
    Organization,
    Project,
    Task,
    TaskComment,
)


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 1
    autocomplete_fields = ("user",)


class ColumnInline(admin.TabularInline):
    model = Column
    extra = 0


class TaskCommentInline(admin.TabularInline):
    model = TaskComment
    extra = 0
    autocomplete_fields = ("author",)
    readonly_fields = ("created_at",)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name",)


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("name", "contact_person", "organization", "account_manager", "is_active", "created_at")
    list_filter = ("is_active", "organization")
    search_fields = ("name", "contact_person", "email")


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "client", "status", "created_by", "created_at")
    list_filter = ("status", "organization", "client")
    search_fields = ("name", "description")
    inlines = (MembershipInline,)


@admin.register(Board)
class BoardAdmin(admin.ModelAdmin):
    list_display = ("project", "created_at")
    inlines = (ColumnInline,)


@admin.register(Column)
class ColumnAdmin(admin.ModelAdmin):
    list_display = ("name", "board", "position", "is_done")
    list_editable = ("is_done",)
    list_filter = ("board__project", "is_done")


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
    list_display = ("title", "column", "assignee", "priority", "due_date", "position")
    list_filter = ("priority", "column__board__project")
    search_fields = ("title", "description")
    autocomplete_fields = ("assignee",)
    inlines = (TaskCommentInline,)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "project", "role", "joined_at")
    list_filter = ("role", "project")


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ("name", "ico", "status", "contacted_from_email", "assigned_to", "converted_client", "last_seen")
    list_filter = ("status",)
    search_fields = ("name", "ico", "email", "categories", "contacted_from_email")
    autocomplete_fields = ("assigned_to", "converted_client")
    readonly_fields = ("dedup_key", "content_hash", "first_seen", "last_seen", "last_changed")


@admin.register(TaskComment)
class TaskCommentAdmin(admin.ModelAdmin):
    list_display = ("task", "author", "created_at")
    search_fields = ("body",)
    autocomplete_fields = ("task", "author")
