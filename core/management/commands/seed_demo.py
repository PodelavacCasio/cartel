"""
Populate the database with a realistic demo dataset.

    python manage.py seed_demo

Creates the platform operator (superuser), two tenant firms each with their own
manager + members, a client and a project per firm (with the default board +
columns) and a handful of tasks. Demonstrates the multi-tenant visibility:
each firm only sees its own clients/projects/tasks, the operator sees all.
Idempotent-ish: running it again will create duplicate projects, so run on a
fresh DB.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import Profile
from core.models import Client, Membership, Organization, Project, Task, TaskComment


class Command(BaseCommand):
    help = "Vytvoří demo data (uživatelé, klienti, projekty, úkoly)."

    def handle(self, *args, **options):
        today = timezone.localdate()

        def make_user(username, first, last, role, organization=None, password="heslo1234"):
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"first_name": first, "last_name": last, "email": f"{username}@firma.cz"},
            )
            if created:
                user.set_password(password)
                user.save()
            profile = user.profile
            profile.role = role
            profile.organization = organization
            profile.save()
            return user

        # Two tenant firms the platform is provided to.
        alfa, _ = Organization.objects.get_or_create(
            name="Studio Alfa", defaults={"note": "Webové studio"}
        )
        beta, _ = Organization.objects.get_or_create(
            name="Agentura Beta", defaults={"note": "Marketingová agentura"}
        )

        # The operator: a superuser with no organization — sees every firm.
        admin = make_user("admin", "Alena", "Adminová", Profile.Role.ADMIN)
        admin.is_staff = admin.is_superuser = True
        admin.save()

        # Firm A — Studio Alfa
        manager = make_user("manazer", "Marek", "Manažer", Profile.Role.MANAGER, alfa)
        eva = make_user("eva", "Eva", "Nováková", Profile.Role.MEMBER, alfa)
        petr = make_user("petr", "Petr", "Svoboda", Profile.Role.MEMBER, alfa)
        # Firm B — Agentura Beta
        jana = make_user("jana", "Jana", "Dvořáková", Profile.Role.MANAGER, beta)
        tomas = make_user("tomas", "Tomáš", "Horák", Profile.Role.MEMBER, beta)

        acme, _ = Client.objects.get_or_create(
            name="ACME s.r.o.",
            defaults={
                "contact_person": "Karel Veselý",
                "email": "karel@acme.cz",
                "phone": "+420 777 123 456",
                "account_manager": manager,
                "organization": alfa,
            },
        )
        globex, _ = Client.objects.get_or_create(
            name="Globex a.s.",
            defaults={
                "contact_person": "Lucie Malá",
                "email": "lucie@globex.cz",
                "account_manager": jana,
                "organization": beta,
            },
        )

        web = Project.objects.create(
            name="Redesign webu ACME",
            description="Kompletní redesign firemního webu a CMS.",
            client=acme,
            organization=alfa,
            created_by=manager,
        )
        app = Project.objects.create(
            name="Mobilní aplikace Globex",
            description="Nová iOS/Android aplikace pro zákazníky.",
            client=globex,
            organization=beta,
            created_by=jana,
        )

        Membership.objects.create(project=web, user=manager, role=Membership.Role.LEAD)
        Membership.objects.create(project=web, user=eva, role=Membership.Role.MEMBER)
        Membership.objects.create(project=web, user=petr, role=Membership.Role.MEMBER)

        Membership.objects.create(project=app, user=jana, role=Membership.Role.LEAD)
        Membership.objects.create(project=app, user=tomas, role=Membership.Role.MEMBER)

        def cols(project):
            return list(project.board.columns.order_by("position"))

        todo, doing, done = cols(web)
        wireframes = Task.objects.create(
            column=todo, title="Návrh wireframů", assignee=eva,
            priority=Task.Priority.HIGH, due_date=today + timedelta(days=3),
            created_by=manager, position=0,
            description="Vytvořit wireframy hlavních stránek.",
        )
        TaskComment.objects.create(
            task=wireframes, author=manager,
            body="Začni prosím homepage a kontaktní stránkou.",
        )
        TaskComment.objects.create(
            task=wireframes, author=eva,
            body="Jasně, první návrhy pošlu do středy.",
        )
        Task.objects.create(
            column=todo, title="Příprava obsahu", assignee=petr,
            priority=Task.Priority.MEDIUM, due_date=today + timedelta(days=7),
            created_by=manager, position=1,
        )
        Task.objects.create(
            column=doing, title="Implementace homepage", assignee=eva,
            priority=Task.Priority.URGENT, due_date=today + timedelta(days=1),
            created_by=manager, position=0,
        )
        Task.objects.create(
            column=done, title="Schválení grafiky", assignee=manager,
            priority=Task.Priority.LOW, created_by=manager, position=0,
        )

        a_todo, a_doing, a_done = cols(app)
        Task.objects.create(
            column=a_todo, title="API návrh", assignee=jana,
            priority=Task.Priority.HIGH, due_date=today + timedelta(days=5),
            created_by=jana, position=0,
        )
        Task.objects.create(
            column=a_doing, title="Přihlašovací obrazovka", assignee=tomas,
            priority=Task.Priority.MEDIUM, due_date=today - timedelta(days=1),
            created_by=jana, position=0,
            description="Obrazovka po termínu – ukázka zvýraznění.",
        )

        self.stdout.write(self.style.SUCCESS("Demo data vytvořena."))
        self.stdout.write("Přihlášení (heslo u všech: heslo1234):")
        self.stdout.write("  admin = provozovatel (vidí vše)")
        self.stdout.write("  Studio Alfa:    manazer (manažer), eva, petr")
        self.stdout.write("  Agentura Beta:  jana (manažer), tomas")
