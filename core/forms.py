from django import forms
from django.contrib.auth.models import User

from .models import (
    Client,
    Column,
    Lead,
    Membership,
    Organization,
    Project,
    Task,
    TaskComment,
)
from .scraper import DEFAULT_URL


def _add_org_field(form, allow_org_choice):
    """Give the platform operator an explicit *Firma* selector.

    Tenant users never choose an organization — theirs is fixed and assigned by
    the view — so the field appears only when ``allow_org_choice`` is set (i.e.
    the editor is a superuser/operator).
    """
    if allow_org_choice:
        form.fields["organization"] = forms.ModelChoiceField(
            queryset=Organization.objects.filter(is_active=True),
            label="Firma",
            required=True,
        )
        if form.instance.pk and form.instance.organization_id:
            form.fields["organization"].initial = form.instance.organization_id


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = (
            "name",
            "contact_person",
            "email",
            "phone",
            "account_manager",
            "is_active",
            "notes",
        )
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, organization=None, allow_org_choice=False, **kwargs):
        super().__init__(*args, **kwargs)
        # Account managers are managing-role users; scoped to the tenant unless
        # the operator is editing across organizations.
        managers = User.objects.filter(profile__role__in=["admin", "manager"])
        if organization is not None and not allow_org_choice:
            managers = managers.filter(profile__organization=organization)
        self.fields["account_manager"].queryset = managers.order_by("username")
        self.fields["account_manager"].label_from_instance = _user_label
        _add_org_field(self, allow_org_choice)


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ("name", "description", "client", "status")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, organization=None, allow_org_choice=False, **kwargs):
        super().__init__(*args, **kwargs)
        # A project can only point at a client from its own organization.
        clients = Client.objects.all()
        if organization is not None and not allow_org_choice:
            clients = clients.filter(organization=organization)
        self.fields["client"].queryset = clients.order_by("name")
        _add_org_field(self, allow_org_choice)


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ("title", "description", "column", "assignee", "priority", "due_date")
        widgets = {
            "description": forms.Textarea(attrs={"rows": 4}),
            "due_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        if project is None and self.instance.pk:
            project = self.instance.project
        if project is not None:
            self.fields["column"].queryset = Column.objects.filter(
                board__project=project
            )
            # Assignee must be a member of the project.
            self.fields["assignee"].queryset = User.objects.filter(
                memberships__project=project
            ).distinct().order_by("username")
            self.fields["assignee"].label_from_instance = _user_label


class MembershipForm(forms.ModelForm):
    class Meta:
        model = Membership
        fields = ("user", "role")

    def __init__(self, *args, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = project
        if project is not None:
            already = project.memberships.values_list("user_id", flat=True)
            candidates = User.objects.exclude(id__in=already)
            # Only users of the project's own tenant can join its board.
            if project.organization_id:
                candidates = candidates.filter(
                    profile__organization_id=project.organization_id
                )
            self.fields["user"].queryset = candidates.order_by("username")
        self.fields["user"].label_from_instance = _user_label

    def save(self, commit=True):
        membership = super().save(commit=False)
        if self.project is not None:
            membership.project = self.project
        if commit:
            membership.save()
        return membership


class ColumnForm(forms.ModelForm):
    class Meta:
        model = Column
        fields = ("name",)


class LeadForm(forms.ModelForm):
    """Triage a scraped lead: set its status, owner and notes."""

    class Meta:
        model = Lead
        fields = ("status", "assigned_to", "contacted_from_email", "notes")
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Leads are owned by the people who manage the client register.
        self.fields["assigned_to"].queryset = User.objects.filter(
            profile__role__in=["admin", "manager"]
        ).order_by("username")
        self.fields["assigned_to"].label_from_instance = _user_label


class LeadScrapeForm(forms.Form):
    """Kick off a zivefirmy.cz crawl from the UI."""

    url = forms.CharField(
        label="URL výpisu nebo profilu firmy",
        initial=DEFAULT_URL,
        widget=forms.TextInput(attrs={"placeholder": DEFAULT_URL}),
    )
    from_page = forms.IntegerField(label="Od stránky", min_value=1, initial=1)
    to_page = forms.IntegerField(label="Do stránky", min_value=1, initial=2)
    delay = forms.FloatField(
        label="Prodleva mezi požadavky (s)", min_value=0.5, initial=2.0
    )
    single = forms.BooleanField(
        label="URL je profil jediné firmy", required=False
    )

    def clean(self):
        cleaned = super().clean()
        frm, to = cleaned.get("from_page"), cleaned.get("to_page")
        if frm and to and frm > to:
            self.add_error("to_page", "Musí být ≥ „Od stránky“.")
        return cleaned


class OrganizationForm(forms.ModelForm):
    """Create / edit a tenant company. Operator-only."""

    class Meta:
        model = Organization
        fields = ("name", "note", "is_active")


class AssignOrgForm(forms.Form):
    """Operator action: move a user into a tenant organization."""

    user = forms.ModelChoiceField(
        queryset=User.objects.filter(is_superuser=False).order_by("username"),
        label="Uživatel",
    )
    organization = forms.ModelChoiceField(
        queryset=Organization.objects.all(),
        label="Firma",
        required=False,
        help_text="Prázdné = bez firmy.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].label_from_instance = _user_label


class TaskCommentForm(forms.ModelForm):
    """Add a note to a task."""

    class Meta:
        model = TaskComment
        fields = ("body",)
        widgets = {
            "body": forms.Textarea(
                attrs={"rows": 3, "placeholder": "Napsat poznámku…"}
            ),
        }
        labels = {"body": ""}


def _user_label(user):
    full = user.get_full_name()
    return f"{full} ({user.username})" if full else user.username
