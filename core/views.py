import csv
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import scraper
from .forms import (
    AssignOrgForm,
    ClientForm,
    ColumnForm,
    LeadForm,
    LeadScrapeForm,
    MembershipForm,
    OrganizationForm,
    ProjectForm,
    TaskCommentForm,
    TaskForm,
)
from .models import Client, Column, Lead, Membership, Organization, Project, Task
from .permissions import (
    can_edit_board,
    can_edit_project,
    can_manage_clients,
    can_view_project,
    in_same_org,
    is_operator,
    manager_required,
    operator_required,
    org_id_of,
    visible_clients,
    visible_projects,
)

logger = logging.getLogger("core.scraper")


# --- Dashboard ---------------------------------------------------------------
@login_required
def dashboard(request):
    user = request.user
    profile = user.profile

    # Tenant scope: operator sees all projects, an org manager/admin sees their
    # whole org, a plain member sees only the projects they belong to.
    if profile.is_operator or profile.is_admin or profile.is_manager:
        projects = visible_projects(user)
    else:
        projects = visible_projects(user).filter(memberships__user=user).distinct()
    project_total = projects.count()
    projects = projects.select_related("client").annotate(
        num_tasks=Count("board__columns__tasks", distinct=True)
    )[:8]

    assigned = Task.objects.filter(assignee=user).select_related(
        "column", "column__board__project"
    )
    # Active = not in a "done" column; completed = in a "done" column.
    my_tasks = assigned.filter(column__is_done=False).order_by("due_date", "-priority")[:10]
    my_done_tasks = assigned.filter(column__is_done=True).order_by("-updated_at")[:10]

    context = {
        "projects": projects,
        "my_tasks": my_tasks,
        "my_done_tasks": my_done_tasks,
        "stats": {
            "projects": project_total,
            "clients": visible_clients(user).count(),
            "open_tasks": assigned.filter(column__is_done=False).count(),
            "done_tasks": assigned.filter(column__is_done=True).count(),
        },
    }
    return render(request, "core/dashboard.html", context)


# --- Clients -----------------------------------------------------------------
@login_required
def client_list(request):
    if not can_manage_clients(request.user):
        raise PermissionDenied("Správa klientů je dostupná jen manažerům a adminům.")
    query = request.GET.get("q", "").strip()
    clients = visible_clients(request.user).select_related(
        "organization"
    ).annotate(num_projects=Count("projects"))
    if query:
        clients = clients.filter(
            Q(name__icontains=query) | Q(contact_person__icontains=query)
        )
    return render(
        request,
        "core/client_list.html",
        {"clients": clients, "query": query, "is_operator": is_operator(request.user)},
    )


@login_required
def client_detail(request, pk):
    if not can_manage_clients(request.user):
        raise PermissionDenied
    client = get_object_or_404(Client.objects.select_related("organization"), pk=pk)
    if not in_same_org(request.user, client):
        raise PermissionDenied("Tento klient patří jiné firmě.")
    return render(request, "core/client_detail.html", {"client": client})


@login_required
@manager_required
def client_create(request):
    operator = is_operator(request.user)
    org = org_id_of(request.user)
    if not operator and org is None:
        raise PermissionDenied("Nejste přiřazeni k žádné firmě.")
    form = ClientForm(
        request.POST or None,
        organization=request.user.profile.organization,
        allow_org_choice=operator,
    )
    if request.method == "POST" and form.is_valid():
        client = form.save(commit=False)
        # Tenant users get their own org; the operator picks one in the form.
        client.organization = (
            form.cleaned_data["organization"] if operator else request.user.profile.organization
        )
        client.save()
        messages.success(request, f"Klient „{client.name}“ byl vytvořen.")
        return redirect(client)
    return render(
        request, "core/client_form.html", {"form": form, "title": "Nový klient"}
    )


@login_required
@manager_required
def client_edit(request, pk):
    client = get_object_or_404(Client, pk=pk)
    if not in_same_org(request.user, client):
        raise PermissionDenied("Tento klient patří jiné firmě.")
    operator = is_operator(request.user)
    form = ClientForm(
        request.POST or None,
        instance=client,
        organization=client.organization,
        allow_org_choice=operator,
    )
    if request.method == "POST" and form.is_valid():
        client = form.save(commit=False)
        if operator:
            client.organization = form.cleaned_data["organization"]
        client.save()
        messages.success(request, "Klient byl uložen.")
        return redirect(client)
    return render(
        request,
        "core/client_form.html",
        {"form": form, "title": f"Úprava: {client.name}"},
    )


# --- Projects ----------------------------------------------------------------
@login_required
def project_list(request):
    user = request.user
    profile = user.profile
    if profile.is_operator or profile.is_admin or profile.is_manager:
        projects = visible_projects(user)
    else:
        projects = visible_projects(user).filter(memberships__user=user).distinct()
    projects = projects.select_related("client", "organization").annotate(
        num_tasks=Count("board__columns__tasks", distinct=True),
        num_members=Count("memberships", distinct=True),
    )
    return render(
        request,
        "core/project_list.html",
        {"projects": projects, "is_operator": is_operator(user)},
    )


@login_required
def project_detail(request, pk):
    """The kanban board for a project."""
    project = get_object_or_404(
        Project.objects.select_related("client", "board"), pk=pk
    )
    if not can_view_project(request.user, project):
        raise PermissionDenied("Nemáte přístup k tomuto projektu.")

    columns = (
        project.board.columns.prefetch_related(
            "tasks__assignee", "tasks__assignee__profile"
        )
        .all()
    )
    context = {
        "project": project,
        "columns": columns,
        "can_edit": can_edit_board(request.user, project),
        "can_manage": can_edit_project(request.user, project),
        "memberships": project.memberships.select_related("user", "user__profile"),
    }
    return render(request, "core/project_detail.html", context)


@login_required
@manager_required
def project_create(request):
    operator = is_operator(request.user)
    if not operator and org_id_of(request.user) is None:
        raise PermissionDenied("Nejste přiřazeni k žádné firmě.")
    form = ProjectForm(
        request.POST or None,
        organization=request.user.profile.organization,
        allow_org_choice=operator,
    )
    if request.method == "POST" and form.is_valid():
        project = form.save(commit=False)
        project.organization = (
            form.cleaned_data["organization"] if operator else request.user.profile.organization
        )
        project.created_by = request.user
        project.save()  # signal builds the board + default columns
        # Creator becomes the project lead.
        Membership.objects.create(
            project=project, user=request.user, role=Membership.Role.LEAD
        )
        messages.success(request, f"Projekt „{project.name}“ byl vytvořen.")
        return redirect(project)
    return render(
        request, "core/project_form.html", {"form": form, "title": "Nový projekt"}
    )


@login_required
def project_edit(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if not can_edit_project(request.user, project):
        raise PermissionDenied
    operator = is_operator(request.user)
    form = ProjectForm(
        request.POST or None,
        instance=project,
        organization=project.organization,
        allow_org_choice=operator,
    )
    if request.method == "POST" and form.is_valid():
        project = form.save(commit=False)
        if operator:
            project.organization = form.cleaned_data["organization"]
        project.save()
        messages.success(request, "Projekt byl uložen.")
        return redirect(project)
    return render(
        request,
        "core/project_form.html",
        {"form": form, "title": f"Úprava: {project.name}"},
    )


# --- Memberships -------------------------------------------------------------
@login_required
def membership_add(request, project_id):
    project = get_object_or_404(Project, pk=project_id)
    if not can_edit_project(request.user, project):
        raise PermissionDenied
    form = MembershipForm(request.POST or None, project=project)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Člen byl přidán do projektu.")
        return redirect(project)
    return render(
        request,
        "core/membership_form.html",
        {"form": form, "project": project},
    )


@login_required
@require_POST
def membership_remove(request, pk):
    membership = get_object_or_404(Membership, pk=pk)
    project = membership.project
    if not can_edit_project(request.user, project):
        raise PermissionDenied
    membership.delete()
    messages.info(request, "Člen byl odebrán z projektu.")
    return redirect(project)


# --- Tasks -------------------------------------------------------------------
@login_required
def task_create(request, project_id):
    project = get_object_or_404(Project, pk=project_id)
    if not can_edit_board(request.user, project):
        raise PermissionDenied
    initial = {}
    column_id = request.GET.get("column")
    if column_id:
        initial["column"] = column_id
    form = TaskForm(request.POST or None, project=project, initial=initial)
    if request.method == "POST" and form.is_valid():
        task = form.save(commit=False)
        task.created_by = request.user
        task.position = task.column.next_task_position
        task.save()
        messages.success(request, "Úkol byl vytvořen.")
        return redirect(project)
    return render(
        request,
        "core/task_form.html",
        {"form": form, "project": project, "title": "Nový úkol"},
    )


@login_required
def task_detail(request, pk):
    task = get_object_or_404(
        Task.objects.select_related("column__board__project", "assignee"), pk=pk
    )
    if not can_view_project(request.user, task.project):
        raise PermissionDenied

    form = TaskCommentForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            comment = form.save(commit=False)
            comment.task = task
            comment.author = request.user
            comment.save()
            messages.success(request, "Poznámka byla přidána.")
            return redirect(task)
    comments = task.comments.select_related("author", "author__profile")
    return render(
        request,
        "core/task_detail.html",
        {"task": task, "comments": comments, "comment_form": form},
    )


@login_required
def task_edit(request, pk):
    task = get_object_or_404(Task.objects.select_related("column__board__project"), pk=pk)
    project = task.project
    if not can_edit_board(request.user, project):
        raise PermissionDenied
    form = TaskForm(request.POST or None, instance=task, project=project)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Úkol byl uložen.")
        return redirect(project)
    return render(
        request,
        "core/task_form.html",
        {"form": form, "project": project, "title": f"Úprava: {task.title}"},
    )


@login_required
@require_POST
def task_delete(request, pk):
    task = get_object_or_404(Task, pk=pk)
    project = task.project
    if not can_edit_board(request.user, project):
        raise PermissionDenied
    task.delete()
    messages.info(request, "Úkol byl smazán.")
    return redirect(project)


@login_required
@require_POST
def task_move(request):
    """AJAX endpoint: persist a drag-and-drop move on the kanban board.

    Expects JSON ``{"task": id, "column": id, "order": [taskId, ...]}`` where
    ``order`` is the full ordered list of task ids in the destination column.
    """
    try:
        payload = json.loads(request.body)
        task = Task.objects.select_related("column__board__project").get(
            pk=payload["task"]
        )
        target_column = Column.objects.select_related("board__project").get(
            pk=payload["column"]
        )
    except (KeyError, ValueError, Task.DoesNotExist, Column.DoesNotExist):
        return JsonResponse({"ok": False, "error": "Neplatný požadavek."}, status=400)

    project = task.project
    # The card can only move within its own project's board.
    if target_column.board.project_id != project.id:
        return JsonResponse({"ok": False, "error": "Sloupec mimo projekt."}, status=400)
    if not can_edit_board(request.user, project):
        return JsonResponse({"ok": False, "error": "Bez oprávnění."}, status=403)

    task.column = target_column
    task.save(update_fields=["column", "updated_at"])

    # Re-index the destination column according to the supplied order.
    order = payload.get("order", [])
    for index, task_id in enumerate(order):
        Task.objects.filter(pk=task_id, column=target_column).update(position=index)

    return JsonResponse({"ok": True, "status": target_column.name})


# --- Leads (scraped prospects) -----------------------------------------------
def _filter_leads(request):
    """Build the lead queryset from the ``q`` / ``status`` GET params.

    Leads are a shared pool across all tenants (no organization scoping), so the
    list and the CSV export agree on exactly what the filters select.
    Returns ``(queryset, query, status)``.
    """
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    leads = Lead.objects.select_related("assigned_to", "converted_client")
    if query:
        leads = leads.filter(
            Q(name__icontains=query)
            | Q(ico__icontains=query)
            | Q(email__icontains=query)
            | Q(categories__icontains=query)
        )
    if status:
        leads = leads.filter(status=status)
    return leads, query, status


@login_required
def lead_list(request):
    if not can_manage_clients(request.user):
        raise PermissionDenied("Leady jsou dostupné jen manažerům a adminům.")
    leads, query, status = _filter_leads(request)
    context = {
        "leads": leads,
        "query": query,
        "status": status,
        "status_choices": Lead.Status.choices,
        "total": Lead.objects.count(),
        "new_count": Lead.objects.filter(status=Lead.Status.NEW).count(),
    }
    return render(request, "core/lead_list.html", context)


# CSV column order — readable Czech headers paired with the Lead attribute (or a
# callable) that produces each cell.
LEAD_EXPORT_COLUMNS = [
    ("Název", lambda l: l.name),
    ("IČO", lambda l: l.ico),
    ("ID firmy", lambda l: l.firm_id),
    ("Adresa", lambda l: l.address),
    ("Telefon", lambda l: l.phone),
    ("E-mail", lambda l: l.email),
    ("Web", lambda l: l.website),
    ("Obory", lambda l: l.categories),
    ("Stav", lambda l: l.get_status_display()),
    ("Osloveno z e-mailu", lambda l: l.contacted_from_email),
    ("Přiřazeno", lambda l: (
        l.assigned_to.get_full_name() or l.assigned_to.username
    ) if l.assigned_to else ""),
    ("Klient", lambda l: l.converted_client.name if l.converted_client else ""),
    ("Poznámky", lambda l: l.notes),
    ("Zdrojová URL", lambda l: l.url),
    ("Poprvé viděno", lambda l: l.first_seen.strftime("%Y-%m-%d %H:%M")),
    ("Naposledy viděno", lambda l: l.last_seen.strftime("%Y-%m-%d %H:%M")),
    ("Naposledy změněno", lambda l: l.last_changed.strftime("%Y-%m-%d %H:%M")),
]


def _leads_csv_response(leads, filename_prefix):
    """Build an Excel-friendly CSV download from an iterable of leads."""
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="{filename_prefix}-{stamp}.csv"'
    )
    response.write("﻿")  # UTF-8 BOM so Excel detects the encoding

    writer = csv.writer(response, delimiter=";")  # ; = Czech Excel default
    writer.writerow([header for header, _ in LEAD_EXPORT_COLUMNS])
    for lead in leads:
        writer.writerow([getter(lead) for _, getter in LEAD_EXPORT_COLUMNS])
    return response


@login_required
def lead_export(request):
    """Stream the currently filtered leads as an Excel-friendly CSV."""
    if not can_manage_clients(request.user):
        raise PermissionDenied("Leady jsou dostupné jen manažerům a adminům.")
    leads, _query, _status = _filter_leads(request)
    return _leads_csv_response(leads.order_by("name"), "leady")


@login_required
@manager_required
@require_POST
def lead_export_new(request):
    """Export up to ``limit`` never-contacted leads, then mark them contacted.

    The GUI counterpart of the scraper's ``--export-new --limit``: hand a batch
    of fresh leads to whoever works the phones and flip them to *Kontaktován* in
    the same step so the next batch never overlaps. Oldest finds go first.
    """
    try:
        limit = int(request.POST.get("limit", 0))
    except (TypeError, ValueError):
        limit = 0
    if limit < 1:
        messages.error(request, "Zadejte počet leadů k exportu (alespoň 1).")
        return redirect("lead_list")

    leads = list(
        Lead.objects.filter(status=Lead.Status.NEW).order_by("first_seen", "name")[:limit]
    )
    if not leads:
        messages.info(request, "Žádné nové leady k exportu.")
        return redirect("lead_list")

    # Build the file from the in-memory rows (still flagged "Nový"), then flip
    # them so a re-export hands out the *next* batch instead of the same one.
    # Stamp each lead with the account that did the outreach (the exporter's
    # e-mail), so we always know which mailbox a prospect was approached from.
    response = _leads_csv_response(leads, "nove-leady")
    outreach_email = request.user.email
    updates = {"status": Lead.Status.CONTACTED}
    if outreach_email:
        updates["contacted_from_email"] = outreach_email
    Lead.objects.filter(pk__in=[lead.pk for lead in leads]).update(**updates)
    logger.info(
        "Export %d nových leadů uživatelem %s (%s) → označeno jako kontaktováno.",
        len(leads), request.user, outreach_email or "bez e-mailu",
    )
    return response


@login_required
def lead_detail(request, pk):
    if not can_manage_clients(request.user):
        raise PermissionDenied
    lead = get_object_or_404(
        Lead.objects.select_related("assigned_to", "converted_client"), pk=pk
    )
    return render(request, "core/lead_detail.html", {"lead": lead})


@login_required
@manager_required
def lead_edit(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    form = LeadForm(request.POST or None, instance=lead)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Lead byl uložen.")
        return redirect(lead)
    return render(
        request,
        "core/lead_form.html",
        {"form": form, "lead": lead, "title": f"Úprava: {lead.name}"},
    )


@login_required
@manager_required
@require_POST
def lead_convert(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    if lead.converted_client_id:
        messages.info(request, "Tento lead už byl převeden na klienta.")
        return redirect(lead.converted_client)
    client = scraper.lead_to_client(lead, account_manager=request.user)
    messages.success(request, f"Z leadu vznikl klient „{client.name}“.")
    return redirect(client)


@login_required
@manager_required
@require_POST
def lead_delete(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    lead.delete()
    messages.info(request, "Lead byl smazán.")
    return redirect("lead_list")


@login_required
@manager_required
def lead_scrape(request):
    form = LeadScrapeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            stats = scraper.crawl(
                start_url=data["url"],
                from_page=data["from_page"],
                to_page=data["to_page"],
                delay=data["delay"],
                single=data["single"],
            )
        except Exception as exc:  # network/parse failures shouldn't 500 the page
            logger.exception("Scraping selhal pro URL %s", data["url"])
            messages.error(request, f"Scraping selhal: {exc}")
        else:
            messages.success(
                request,
                f"Hotovo: {stats['scraped']} firem zpracováno "
                f"(nových {stats['NEW']}, aktualizováno {stats['UPDATED']}, "
                f"beze změny {stats['UNCHANGED']}).",
            )
            return redirect("lead_list")
    return render(request, "core/lead_scrape.html", {"form": form})


# --- Columns (light board management) ----------------------------------------
@login_required
@require_POST
def column_add(request, project_id):
    project = get_object_or_404(Project, pk=project_id)
    if not can_edit_project(request.user, project):
        raise PermissionDenied
    form = ColumnForm(request.POST)
    if form.is_valid():
        column = form.save(commit=False)
        column.board = project.board
        last = project.board.columns.order_by("-position").first()
        column.position = (last.position + 1) if last else 0
        column.save()
        messages.success(request, f"Sloupec „{column.name}“ byl přidán.")
    return redirect(project)


# --- Organizations (tenants) — operator only ---------------------------------
@login_required
@operator_required
def organization_list(request):
    organizations = Organization.objects.annotate(
        num_members=Count("members", distinct=True),
        num_clients=Count("clients", distinct=True),
        num_projects=Count("projects", distinct=True),
    )
    return render(
        request,
        "core/organization_list.html",
        {
            "organizations": organizations,
            "form": OrganizationForm(),
            "assign_form": AssignOrgForm(),
            "unassigned": User.objects.filter(
                is_superuser=False, profile__organization__isnull=True
            ).order_by("username"),
        },
    )


@login_required
@operator_required
@require_POST
def organization_create(request):
    form = OrganizationForm(request.POST)
    if form.is_valid():
        org = form.save()
        messages.success(request, f"Firma „{org.name}“ byla vytvořena.")
    else:
        messages.error(request, "Firmu se nepodařilo vytvořit (název už existuje?).")
    return redirect("organization_list")


@login_required
@operator_required
def organization_edit(request, pk):
    org = get_object_or_404(Organization, pk=pk)
    form = OrganizationForm(request.POST or None, instance=org)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Firma byla uložena.")
        return redirect("organization_list")
    return render(
        request,
        "core/organization_form.html",
        {"form": form, "organization": org, "title": f"Úprava firmy: {org.name}"},
    )


@login_required
@operator_required
@require_POST
def organization_delete(request, pk):
    org = get_object_or_404(Organization, pk=pk)
    # CASCADE removes the tenant's clients and projects (and their boards/tasks);
    # its users survive but are detached from any organization (SET_NULL).
    name = org.name
    org.delete()
    messages.info(request, f"Firma „{name}“ byla smazána i s jejími klienty a projekty.")
    return redirect("organization_list")


@login_required
@operator_required
@require_POST
def organization_assign_user(request):
    """Move a user into (or out of) a tenant organization."""
    form = AssignOrgForm(request.POST)
    if form.is_valid():
        user = form.cleaned_data["user"]
        org = form.cleaned_data["organization"]
        user.profile.organization = org
        user.profile.save(update_fields=["organization"])
        where = f"do firmy „{org.name}“" if org else "mimo firmy"
        messages.success(request, f"Uživatel {user.username} byl přeřazen {where}.")
    else:
        messages.error(request, "Přiřazení se nezdařilo.")
    return redirect("organization_list")


# --- Statistics --------------------------------------------------------------
@login_required
def stats(request):
    """Aggregated view of the lead pipeline, client register and task load.

    Leads are a shared pool, so the pipeline figures are global for everyone.
    Clients and tasks are tenant-scoped: an org manager sees only their firm's,
    while the operator sees everything plus a per-firm breakdown.
    """
    if not can_manage_clients(request.user):
        raise PermissionDenied("Statistiky jsou dostupné jen manažerům a adminům.")

    lead_total = Lead.objects.count()
    lead_by_status = [
        {
            "label": label,
            "css": _LEAD_STATUS_CSS[value],
            "count": Lead.objects.filter(status=value).count(),
        }
        for value, label in Lead.Status.choices
    ]
    converted = Lead.objects.filter(status=Lead.Status.CONVERTED).count()
    conversion_rate = round(converted / lead_total * 100, 1) if lead_total else 0.0
    contacted_with_email = Lead.objects.exclude(contacted_from_email="").count()

    clients = visible_clients(request.user)
    tasks = Task.objects.filter(column__board__project__in=visible_projects(request.user))
    task_by_priority = [
        {
            "label": label,
            "css": _TASK_PRIORITY_CSS[value],
            "count": tasks.filter(priority=value).count(),
        }
        for value, label in Task.Priority.choices
    ]

    # Operator-only: how the tenant load is distributed across firms.
    org_rows = []
    if is_operator(request.user):
        for org in Organization.objects.all():
            org_rows.append(
                {
                    "name": org.name,
                    "members": org.members.count(),
                    "clients": org.clients.count(),
                    "projects": org.projects.count(),
                    "tasks": Task.objects.filter(
                        column__board__project__organization=org
                    ).count(),
                }
            )

    context = {
        "lead_total": lead_total,
        "lead_by_status": lead_by_status,
        "converted": converted,
        "conversion_rate": conversion_rate,
        "contacted_with_email": contacted_with_email,
        "client_total": clients.count(),
        "client_active": clients.filter(is_active=True).count(),
        "task_total": tasks.count(),
        "task_open": tasks.filter(column__is_done=False).count(),
        "task_done": tasks.filter(column__is_done=True).count(),
        "task_by_priority": task_by_priority,
        "is_operator": is_operator(request.user),
        "org_rows": org_rows,
    }
    return render(request, "core/stats.html", context)


# CSS class lookups reused by the statistics view so the chips match the rest
# of the app (see Lead.status_css / Task.priority_css).
_LEAD_STATUS_CSS = {
    Lead.Status.NEW: "lead-new",
    Lead.Status.CONTACTED: "lead-contacted",
    Lead.Status.CONVERTED: "lead-converted",
    Lead.Status.REJECTED: "lead-rejected",
}
_TASK_PRIORITY_CSS = {
    Task.Priority.LOW: "prio-low",
    Task.Priority.MEDIUM: "prio-medium",
    Task.Priority.HIGH: "prio-high",
    Task.Priority.URGENT: "prio-urgent",
}