"""
Centralised permission helpers.

Three global roles (on ``accounts.Profile``):

* **admin**   – unrestricted.
* **manager** – manages the client register, creates projects, assigns members.
* **member**  – works inside projects they belong to.

Plus a per-project role on ``Membership`` (lead / member).
"""
from functools import wraps

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import Client, Project


def _profile(user):
    return getattr(user, "profile", None)


# --- Multi-tenancy -----------------------------------------------------------
def is_operator(user):
    """The platform operator (provozovatel) — a Django superuser who stands
    above all tenants and sees every organization's data."""
    return bool(getattr(user, "is_superuser", False))


def org_id_of(user):
    """The id of the tenant the user belongs to (``None`` for the operator)."""
    return getattr(_profile(user), "organization_id", None)


def in_same_org(user, obj):
    """True if ``obj`` belongs to the user's tenant (operator: always)."""
    if is_operator(user):
        return True
    oid = org_id_of(user)
    return oid is not None and getattr(obj, "organization_id", None) == oid


def visible_projects(user):
    """Projects the user may see: all for the operator, else own tenant's."""
    qs = Project.objects.all()
    if is_operator(user):
        return qs
    return qs.filter(organization_id=org_id_of(user))


def visible_clients(user):
    """Clients the user may see: all for the operator, else own tenant's."""
    qs = Client.objects.all()
    if is_operator(user):
        return qs
    return qs.filter(organization_id=org_id_of(user))


def can_manage_clients(user):
    prof = _profile(user)
    return bool(prof and prof.can_manage_clients)


def can_manage_projects(user):
    prof = _profile(user)
    return bool(prof and prof.can_manage_projects)


def can_view_project(user, project):
    """Operator sees all. Otherwise the project must belong to the user's
    tenant, and they must be a manager/admin of it or a member."""
    if is_operator(user):
        return True
    if not in_same_org(user, project):
        return False
    prof = _profile(user)
    if prof and (prof.is_admin or prof.is_manager):
        return True
    return project.has_member(user)


def can_edit_project(user, project):
    """Edit project meta / manage members: operator, or a same-tenant
    admin/manager, or the project lead."""
    if is_operator(user):
        return True
    if not in_same_org(user, project):
        return False
    prof = _profile(user)
    if prof and (prof.is_admin or prof.is_manager):
        return True
    return project.memberships.filter(user=user, role="lead").exists()


def can_edit_board(user, project):
    """Create/move/edit tasks: any member of the project (or manager/admin)."""
    return can_view_project(user, project)


# --- View decorators ---------------------------------------------------------
def manager_required(view_func):
    """Allow only users who may manage clients/projects (manager or admin)."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not can_manage_projects(request.user):
            raise PermissionDenied("Tato akce vyžaduje roli manažera nebo administrátora.")
        return view_func(request, *args, **kwargs)

    return _wrapped


def operator_required(view_func):
    """Allow only the platform operator (superuser)."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not is_operator(request.user):
            raise PermissionDenied("Tato sekce je dostupná jen provozovateli.")
        return view_func(request, *args, **kwargs)

    return _wrapped


def project_access_required(view_func):
    """Ensure the user may view the project identified by ``pk``/``project_id``."""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        pk = kwargs.get("pk") or kwargs.get("project_id")
        project = get_object_or_404(Project, pk=pk)
        if not can_view_project(request.user, project):
            raise PermissionDenied("Nemáte přístup k tomuto projektu.")
        request.project = project
        return view_func(request, *args, **kwargs)

    return _wrapped
