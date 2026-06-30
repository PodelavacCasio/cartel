from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("stats/", views.stats, name="stats"),
    # Organizations (tenants) — operator only
    path("firmy/", views.organization_list, name="organization_list"),
    path("firmy/new/", views.organization_create, name="organization_create"),
    path("firmy/assign/", views.organization_assign_user, name="organization_assign_user"),
    path("firmy/<int:pk>/edit/", views.organization_edit, name="organization_edit"),
    path("firmy/<int:pk>/delete/", views.organization_delete, name="organization_delete"),
    # Clients
    path("clients/", views.client_list, name="client_list"),
    path("clients/new/", views.client_create, name="client_create"),
    path("clients/<int:pk>/", views.client_detail, name="client_detail"),
    path("clients/<int:pk>/edit/", views.client_edit, name="client_edit"),
    # Leads (scraped prospects)
    path("leads/", views.lead_list, name="lead_list"),
    path("leads/export/", views.lead_export, name="lead_export"),
    path("leads/export-new/", views.lead_export_new, name="lead_export_new"),
    path("leads/scrape/", views.lead_scrape, name="lead_scrape"),
    path("leads/<int:pk>/", views.lead_detail, name="lead_detail"),
    path("leads/<int:pk>/edit/", views.lead_edit, name="lead_edit"),
    path("leads/<int:pk>/convert/", views.lead_convert, name="lead_convert"),
    path("leads/<int:pk>/delete/", views.lead_delete, name="lead_delete"),
    # Projects
    path("projects/", views.project_list, name="project_list"),
    path("projects/new/", views.project_create, name="project_create"),
    path("projects/<int:pk>/", views.project_detail, name="project_detail"),
    path("projects/<int:pk>/edit/", views.project_edit, name="project_edit"),
    # Memberships
    path("projects/<int:project_id>/members/add/", views.membership_add, name="membership_add"),
    path("members/<int:pk>/remove/", views.membership_remove, name="membership_remove"),
    # Columns
    path("projects/<int:project_id>/columns/add/", views.column_add, name="column_add"),
    # Tasks
    path("projects/<int:project_id>/tasks/new/", views.task_create, name="task_create"),
    path("tasks/<int:pk>/", views.task_detail, name="task_detail"),
    path("tasks/<int:pk>/edit/", views.task_edit, name="task_edit"),
    path("tasks/<int:pk>/delete/", views.task_delete, name="task_delete"),
    path("tasks/move/", views.task_move, name="task_move"),
]
