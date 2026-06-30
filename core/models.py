"""
Domain models for the ViceInter organization system.

Relationship overview
---------------------
    User (django.contrib.auth) ──1:1── Profile          (global role)
    Client ──N:1── User (account_manager)
    Project ──N:1── Client            (a project may serve one client)
    Project ──1:1── Board             (the project's kanban board)
    Board ──1:N── Column              (To do / In progress / Done ...)
    Column ──1:N── Task
    Task ──N:1── User (assignee)
    Project ──M:N── User  *through*  Membership   (team + per-project role)

The kanban *status* of a task is expressed by the ``Column`` it sits in, so we
do not duplicate it as a separate field — moving a card between columns is the
single source of truth for its state.
"""
from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone


class Organization(models.Model):
    """A tenant company the platform is provided to.

    Each user belongs to one organization (via ``accounts.Profile``) and sees
    only that organization's clients, projects and tasks. The platform operator
    — a Django superuser — is not tied to any organization and sees everything
    across all tenants.

    Leads are a deliberately *shared* pool and are **not** scoped here: every
    tenant works the same prospect list, and the operator sees all of it,
    including the e-mail of the account each lead was contacted from.
    """

    name = models.CharField("Název firmy", max_length=200, unique=True)
    note = models.CharField("Poznámka", max_length=255, blank=True)
    is_active = models.BooleanField("Aktivní", default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Firma"
        verbose_name_plural = "Firmy"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("organization_list")


class Client(models.Model):
    """A customer the team works for. Maintained by managers/admins.

    Scoped to one :class:`Organization` (tenant); only that tenant's members
    and the platform operator can see it.
    """

    name = models.CharField("Název", max_length=200)
    contact_person = models.CharField("Kontaktní osoba", max_length=200, blank=True)
    email = models.EmailField("E-mail", blank=True)
    phone = models.CharField("Telefon", max_length=40, blank=True)
    organization = models.ForeignKey(
        "Organization",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="clients",
        verbose_name="Firma",
    )
    notes = models.TextField("Poznámky", blank=True)
    is_active = models.BooleanField("Aktivní", default=True)
    account_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="managed_clients",
        verbose_name="Odpovědný manažer",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Klient"
        verbose_name_plural = "Klienti"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("client_detail", args=[self.pk])


class Lead(models.Model):
    """A scraped business prospect awaiting triage.

    Leads are imported by the zivefirmy.cz scraper (see ``core.scraper``) and
    deduplicated on a stable key — IČO, then the directory's firm id, then a
    normalized name + postal code. Once a lead is qualified it can be converted
    into a real :class:`Client` in one click, which links the two records and
    flags the lead as converted.

    The scraper only ever touches the *scraped* fields and the bookkeeping
    timestamps; the workflow fields (status, notes, assignee, converted client)
    are owned by the team and are never overwritten by a re-crawl.
    """

    class Status(models.TextChoices):
        NEW = "new", "Nový"
        CONTACTED = "contacted", "Kontaktován"
        CONVERTED = "converted", "Převeden na klienta"
        REJECTED = "rejected", "Zamítnutý"

    # --- Deduplication identity (filled by the scraper) ----------------------
    dedup_key = models.CharField("Klíč deduplikace", max_length=255, unique=True)
    ico = models.CharField("IČO", max_length=20, blank=True, db_index=True)
    firm_id = models.CharField("ID firmy", max_length=40, blank=True, db_index=True)

    # --- Scraped content -----------------------------------------------------
    name = models.CharField("Název", max_length=255)
    address = models.CharField("Adresa", max_length=255, blank=True)
    phone = models.CharField("Telefon", max_length=80, blank=True)
    email = models.EmailField("E-mail", max_length=254, blank=True)
    website = models.URLField("Web", max_length=300, blank=True)
    categories = models.CharField("Obory", max_length=500, blank=True)
    url = models.URLField("Zdrojová URL", max_length=300, blank=True)
    content_hash = models.CharField(max_length=64, blank=True)

    # --- Team workflow (never touched by the scraper) ------------------------
    status = models.CharField(
        "Stav", max_length=20, choices=Status.choices, default=Status.NEW
    )
    contacted_from_email = models.EmailField(
        "Osloveno z e-mailu",
        max_length=254,
        blank=True,
        help_text="E-mail účtu, ze kterého byl lead osloven.",
    )
    notes = models.TextField("Poznámky", blank=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_leads",
        verbose_name="Přiřazeno",
    )
    converted_client = models.ForeignKey(
        "Client",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="source_leads",
        verbose_name="Vzniklý klient",
    )

    # --- Scrape bookkeeping --------------------------------------------------
    first_seen = models.DateTimeField("Poprvé viděno", default=timezone.now)
    last_seen = models.DateTimeField("Naposledy viděno", default=timezone.now)
    last_changed = models.DateTimeField("Naposledy změněno", default=timezone.now)

    class Meta:
        verbose_name = "Lead"
        verbose_name_plural = "Leady"
        ordering = ["-last_seen", "name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("lead_detail", args=[self.pk])

    @property
    def is_converted(self):
        return self.status == self.Status.CONVERTED

    @property
    def status_css(self):
        return {
            self.Status.NEW: "lead-new",
            self.Status.CONTACTED: "lead-contacted",
            self.Status.CONVERTED: "lead-converted",
            self.Status.REJECTED: "lead-rejected",
        }[self.status]


class Project(models.Model):
    """A unit of work. Owns exactly one kanban board and a team of members.

    Scoped to one :class:`Organization` (tenant); visible only to that tenant's
    members and the platform operator.
    """

    class Status(models.TextChoices):
        ACTIVE = "active", "Aktivní"
        ON_HOLD = "on_hold", "Pozastavený"
        ARCHIVED = "archived", "Archivovaný"

    name = models.CharField("Název", max_length=200)
    description = models.TextField("Popis", blank=True)
    organization = models.ForeignKey(
        "Organization",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="projects",
        verbose_name="Firma",
    )
    client = models.ForeignKey(
        Client,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="projects",
        verbose_name="Klient",
    )
    status = models.CharField(
        "Stav", max_length=20, choices=Status.choices, default=Status.ACTIVE
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_projects",
        verbose_name="Vytvořil",
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="Membership",
        related_name="projects",
        verbose_name="Členové",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Projekt"
        verbose_name_plural = "Projekty"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("project_detail", args=[self.pk])

    @property
    def task_count(self):
        return Task.objects.filter(column__board__project=self).count()

    def has_member(self, user):
        return self.memberships.filter(user=user).exists()


class Membership(models.Model):
    """Through model linking a ``User`` to a ``Project`` with a project role."""

    class Role(models.TextChoices):
        LEAD = "lead", "Vedoucí projektu"
        MEMBER = "member", "Člen"

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="memberships"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    role = models.CharField(
        "Role v projektu", max_length=20, choices=Role.choices, default=Role.MEMBER
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Členství"
        verbose_name_plural = "Členství"
        unique_together = ("project", "user")
        ordering = ["project", "user__username"]

    def __str__(self):
        return f"{self.user} → {self.project} ({self.get_role_display()})"

    @property
    def is_lead(self):
        return self.role == self.Role.LEAD


class Board(models.Model):
    """One kanban board per project (1:1)."""

    project = models.OneToOneField(
        Project, on_delete=models.CASCADE, related_name="board"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Tabule"
        verbose_name_plural = "Tabule"

    def __str__(self):
        return f"Tabule – {self.project.name}"

    def create_default_columns(self):
        """Seed the classic three-column kanban layout.

        The last column ("Hotovo") is flagged as the *done* state so finished
        tasks can be told apart from active ones across the app.
        """
        defaults = [("K udělání", False), ("Probíhá", False), ("Hotovo", True)]
        for index, (title, is_done) in enumerate(defaults):
            Column.objects.create(
                board=self, name=title, position=index, is_done=is_done
            )


class Column(models.Model):
    """A vertical lane on the board — represents a task status."""

    board = models.ForeignKey(Board, on_delete=models.CASCADE, related_name="columns")
    name = models.CharField("Název sloupce", max_length=120)
    position = models.PositiveIntegerField("Pořadí", default=0)
    is_done = models.BooleanField(
        "Sloupec „hotovo“",
        default=False,
        help_text="Úkoly v tomto sloupci se počítají jako dokončené.",
    )

    class Meta:
        verbose_name = "Sloupec"
        verbose_name_plural = "Sloupce"
        ordering = ["position", "id"]

    def __str__(self):
        return f"{self.name} ({self.board.project.name})"

    @property
    def next_task_position(self):
        last = self.tasks.order_by("-position").first()
        return (last.position + 1) if last else 0


class Task(models.Model):
    """A single card on the board."""

    class Priority(models.IntegerChoices):
        LOW = 1, "Nízká"
        MEDIUM = 2, "Střední"
        HIGH = 3, "Vysoká"
        URGENT = 4, "Urgentní"

    column = models.ForeignKey(Column, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField("Název", max_length=200)
    description = models.TextField("Popis", blank=True)
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_tasks",
        verbose_name="Přiřazeno",
    )
    priority = models.IntegerField(
        "Priorita", choices=Priority.choices, default=Priority.MEDIUM
    )
    due_date = models.DateField("Termín", null=True, blank=True)
    position = models.PositiveIntegerField("Pořadí ve sloupci", default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_tasks",
        verbose_name="Vytvořil",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Úkol"
        verbose_name_plural = "Úkoly"
        ordering = ["position", "id"]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("task_detail", args=[self.pk])

    @property
    def project(self):
        return self.column.board.project

    @property
    def status(self):
        """The task's status is the name of the column it lives in."""
        return self.column.name

    @property
    def is_completed(self):
        """A task is completed when it sits in a column flagged as done."""
        return self.column.is_done

    @property
    def is_overdue(self):
        if not self.due_date:
            return False
        return self.due_date < timezone.localdate()

    @property
    def priority_css(self):
        return {
            self.Priority.LOW: "prio-low",
            self.Priority.MEDIUM: "prio-medium",
            self.Priority.HIGH: "prio-high",
            self.Priority.URGENT: "prio-urgent",
        }[self.priority]


class TaskComment(models.Model):
    """A note a team member leaves on a task — a lightweight comment thread.

    Comments are ordered oldest-first so a task reads like a running log. The
    author is kept nullable so a comment survives the deletion of its user.
    """

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="task_comments",
        verbose_name="Autor",
    )
    body = models.TextField("Poznámka")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Poznámka k úkolu"
        verbose_name_plural = "Poznámky k úkolům"
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"Poznámka od {self.author} k „{self.task}“"
