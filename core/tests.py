"""Smoke tests covering the core relationships and permission rules."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from accounts.models import Profile
from core import scraper
from core.models import (
    Client,
    Lead,
    Membership,
    Organization,
    Project,
    Task,
    TaskComment,
)


class ProjectBoardTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Firma A")
        self.manager = User.objects.create_user("mgr", password="pw")
        self.manager.profile.role = Profile.Role.MANAGER
        self.manager.profile.organization = self.org
        self.manager.profile.save()

        self.member = User.objects.create_user("mem", password="pw")
        self.member.profile.organization = self.org
        self.member.profile.save()
        # default profile role is "member"

    def test_profile_created_for_new_user(self):
        self.assertTrue(hasattr(self.member, "profile"))
        self.assertEqual(self.member.profile.role, Profile.Role.MEMBER)

    def test_board_and_default_columns_autocreated(self):
        project = Project.objects.create(name="P1", organization=self.org, created_by=self.manager)
        self.assertTrue(hasattr(project, "board"))
        self.assertEqual(project.board.columns.count(), 3)
        self.assertEqual(
            list(project.board.columns.values_list("name", flat=True)),
            ["K udělání", "Probíhá", "Hotovo"],
        )

    def test_task_status_follows_column(self):
        project = Project.objects.create(name="P2", organization=self.org, created_by=self.manager)
        column = project.board.columns.first()
        task = Task.objects.create(column=column, title="T", created_by=self.manager)
        self.assertEqual(task.status, column.name)
        self.assertEqual(task.project, project)

    def test_member_cannot_create_project(self):
        self.client.login(username="mem", password="pw")
        resp = self.client.get(reverse("project_create"))
        self.assertEqual(resp.status_code, 403)

    def test_manager_can_create_project(self):
        self.client.login(username="mgr", password="pw")
        resp = self.client.post(
            reverse("project_create"),
            {"name": "Nový", "description": "", "client": "", "status": "active"},
        )
        self.assertEqual(resp.status_code, 302)
        project = Project.objects.get(name="Nový")
        # Creator becomes lead.
        self.assertTrue(
            project.memberships.filter(user=self.manager, role="lead").exists()
        )

    def test_non_member_denied_board_access(self):
        project = Project.objects.create(name="Secret", organization=self.org, created_by=self.manager)
        self.client.login(username="mem", password="pw")
        resp = self.client.get(reverse("project_detail", args=[project.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_member_can_view_assigned_project(self):
        project = Project.objects.create(name="Open", organization=self.org, created_by=self.manager)
        Membership.objects.create(project=project, user=self.member)
        self.client.login(username="mem", password="pw")
        resp = self.client.get(reverse("project_detail", args=[project.pk]))
        self.assertEqual(resp.status_code, 200)

    def test_done_column_flagged_by_default(self):
        project = Project.objects.create(name="DoneP", organization=self.org, created_by=self.manager)
        done = project.board.columns.get(name="Hotovo")
        self.assertTrue(done.is_done)
        self.assertFalse(project.board.columns.get(name="Probíhá").is_done)

    def test_dashboard_separates_open_and_completed_tasks(self):
        project = Project.objects.create(name="DashP", organization=self.org, created_by=self.manager)
        Membership.objects.create(project=project, user=self.member)
        todo = project.board.columns.get(name="K udělání")
        done = project.board.columns.get(name="Hotovo")
        Task.objects.create(column=todo, title="Aktivní úkol", assignee=self.member)
        Task.objects.create(column=done, title="Hotový úkol", assignee=self.member)

        self.client.login(username="mem", password="pw")
        resp = self.client.get(reverse("dashboard"))
        self.assertEqual(resp.status_code, 200)
        open_tasks = list(resp.context["my_tasks"])
        done_tasks = list(resp.context["my_done_tasks"])
        self.assertEqual([t.title for t in open_tasks], ["Aktivní úkol"])
        self.assertEqual([t.title for t in done_tasks], ["Hotový úkol"])
        self.assertEqual(resp.context["stats"]["open_tasks"], 1)
        self.assertEqual(resp.context["stats"]["done_tasks"], 1)

    def test_task_move_persists_column(self):
        project = Project.objects.create(name="MoveP", organization=self.org, created_by=self.manager)
        Membership.objects.create(project=project, user=self.member)
        todo, doing, _ = project.board.columns.all()
        task = Task.objects.create(column=todo, title="Move me", created_by=self.manager)
        self.client.login(username="mem", password="pw")
        resp = self.client.post(
            reverse("task_move"),
            data={"task": task.id, "column": doing.id, "order": [task.id]},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        task.refresh_from_db()
        self.assertEqual(task.column, doing)


class LeadScraperTests(TestCase):
    """Storage-layer behaviour of the scraper: dedup, change detection, convert."""

    def _rec(self, **over):
        rec = {
            "name": "Auto Novák s.r.o.", "address": "Hlavní 1, 110 00 Praha",
            "phone": "777111222", "email": "info@novak.cz",
            "website": "https://novak.cz", "categories": "Autoservis",
            "ico": "12345678", "url": "https://www.zivefirmy.cz/auto-novak_f100",
        }
        rec.update(over)
        return rec

    def test_new_then_unchanged_then_updated(self):
        self.assertEqual(scraper.upsert_lead(self._rec()), "NEW")
        self.assertEqual(Lead.objects.count(), 1)
        # Same payload again -> no duplicate, no content change.
        self.assertEqual(scraper.upsert_lead(self._rec()), "UNCHANGED")
        self.assertEqual(Lead.objects.count(), 1)
        # Changed phone -> UPDATED, still a single row, last_changed advances.
        lead = Lead.objects.get()
        before = lead.last_changed
        self.assertEqual(scraper.upsert_lead(self._rec(phone="777999000")), "UPDATED")
        self.assertEqual(Lead.objects.count(), 1)
        lead.refresh_from_db()
        self.assertEqual(lead.phone, "777999000")
        self.assertGreaterEqual(lead.last_changed, before)

    def test_dedup_promotes_firm_id_to_ico(self):
        # First seen on a listing without IČO (keyed by firm id), then on the
        # detail page with an IČO — must match, not duplicate.
        scraper.upsert_lead(self._rec(ico=""))
        scraper.upsert_lead(self._rec())
        self.assertEqual(Lead.objects.count(), 1)
        self.assertEqual(Lead.objects.get().dedup_key, "ico:12345678")

    def test_rescrape_keeps_workflow_fields(self):
        scraper.upsert_lead(self._rec())
        lead = Lead.objects.get()
        lead.status = Lead.Status.CONTACTED
        lead.notes = "Volat příští týden"
        lead.save()
        # A re-crawl refreshes content but must not reset triage state.
        scraper.upsert_lead(self._rec(phone="777999000"))
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.CONTACTED)
        self.assertEqual(lead.notes, "Volat příští týden")

    def test_lead_to_client_links_and_is_idempotent(self):
        scraper.upsert_lead(self._rec())
        lead = Lead.objects.get()
        client = scraper.lead_to_client(lead)
        self.assertIsInstance(client, Client)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.CONVERTED)
        self.assertEqual(lead.converted_client, client)
        self.assertIn("12345678", client.notes)  # IČO carried into notes
        # Converting again returns the same client, makes no new one.
        self.assertEqual(scraper.lead_to_client(lead), client)
        self.assertEqual(Client.objects.count(), 1)


class LeadViewTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user("mgr", password="pw")
        self.manager.profile.role = Profile.Role.MANAGER
        self.manager.profile.save()
        self.member = User.objects.create_user("mem", password="pw")
        scraper.upsert_lead({
            "name": "Firma A", "ico": "99999999",
            "url": "https://www.zivefirmy.cz/firma-a_f1",
        })
        self.lead = Lead.objects.get()

    def test_member_cannot_see_leads(self):
        self.client.login(username="mem", password="pw")
        self.assertEqual(self.client.get(reverse("lead_list")).status_code, 403)

    def test_manager_sees_leads(self):
        self.client.login(username="mgr", password="pw")
        self.assertEqual(self.client.get(reverse("lead_list")).status_code, 200)

    def test_convert_view_creates_client(self):
        self.client.login(username="mgr", password="pw")
        resp = self.client.post(reverse("lead_convert", args=[self.lead.pk]))
        self.assertEqual(resp.status_code, 302)
        self.lead.refresh_from_db()
        self.assertIsNotNone(self.lead.converted_client)
        self.assertEqual(self.lead.converted_client.account_manager, self.manager)

    def test_member_cannot_export(self):
        self.client.login(username="mem", password="pw")
        self.assertEqual(self.client.get(reverse("lead_export")).status_code, 403)

    def test_export_returns_csv_with_rows(self):
        self.client.login(username="mgr", password="pw")
        resp = self.client.get(reverse("lead_export"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        self.assertIn("attachment", resp["Content-Disposition"])
        body = resp.content.decode("utf-8-sig")
        self.assertIn("Název", body)        # header row
        self.assertIn("Firma A", body)      # the lead from setUp
        self.assertIn("99999999", body)     # its IČO

    def test_export_new_limits_and_marks_contacted(self):
        # Add more NEW leads so we have a batch of 3 in total.
        for i in range(2, 4):
            scraper.upsert_lead({
                "name": f"Firma {i}", "ico": f"1111111{i}",
                "url": f"https://www.zivefirmy.cz/firma-{i}_f{i}",
            })
        self.assertEqual(Lead.objects.filter(status=Lead.Status.NEW).count(), 3)

        self.client.login(username="mgr", password="pw")
        resp = self.client.post(reverse("lead_export_new"), {"limit": 2})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        body = resp.content.decode("utf-8-sig")
        # Header + 2 data rows.
        self.assertEqual(len([ln for ln in body.splitlines() if ln]), 3)

        # Exactly two leads flipped to contacted; one remains new.
        self.assertEqual(Lead.objects.filter(status=Lead.Status.CONTACTED).count(), 2)
        self.assertEqual(Lead.objects.filter(status=Lead.Status.NEW).count(), 1)

    def test_export_new_rejects_bad_limit(self):
        self.client.login(username="mgr", password="pw")
        resp = self.client.post(reverse("lead_export_new"), {"limit": 0})
        self.assertEqual(resp.status_code, 302)  # redirected back with a message
        self.assertEqual(Lead.objects.filter(status=Lead.Status.CONTACTED).count(), 0)

    def test_export_new_requires_manager(self):
        self.client.login(username="mem", password="pw")
        resp = self.client.post(reverse("lead_export_new"), {"limit": 1})
        self.assertEqual(resp.status_code, 403)

    def test_export_respects_status_filter(self):
        # A second lead in a different status must be excluded by the filter.
        scraper.upsert_lead({
            "name": "Firma B", "ico": "88888888",
            "url": "https://www.zivefirmy.cz/firma-b_f2",
        })
        Lead.objects.filter(name="Firma B").update(status=Lead.Status.REJECTED)
        self.client.login(username="mgr", password="pw")
        resp = self.client.get(reverse("lead_export"), {"status": Lead.Status.NEW})
        body = resp.content.decode("utf-8-sig")
        self.assertIn("Firma A", body)
        self.assertNotIn("Firma B", body)

    def test_export_new_stamps_contacting_account_email(self):
        # The exporter's e-mail is recorded on every lead in the batch.
        self.manager.email = "obchod@firma.cz"
        self.manager.save()
        self.client.login(username="mgr", password="pw")
        resp = self.client.post(reverse("lead_export_new"), {"limit": 1})
        self.assertEqual(resp.status_code, 200)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.CONTACTED)
        self.assertEqual(self.lead.contacted_from_email, "obchod@firma.cz")

    def test_leads_are_shared_across_organizations(self):
        # Leads are a global pool: a manager from any firm sees them all.
        org_b = Organization.objects.create(name="Firma B")
        other = User.objects.create_user("mgr2", password="pw")
        other.profile.role = Profile.Role.MANAGER
        other.profile.organization = org_b
        other.profile.save()
        self.client.login(username="mgr2", password="pw")
        resp = self.client.get(reverse("lead_list"))
        self.assertEqual(resp.status_code, 200)
        names = [l.name for l in resp.context["leads"]]
        self.assertIn("Firma A", names)


class OrganizationTests(TestCase):
    """Multi-tenancy: visibility isolation between firms + operator override."""

    def setUp(self):
        self.operator = User.objects.create_user("op", password="pw")
        self.operator.is_superuser = self.operator.is_staff = True
        self.operator.save()
        self.org = Organization.objects.create(name="Firma A")
        self.manager = User.objects.create_user("mgr", password="pw")
        self.manager.profile.role = Profile.Role.MANAGER
        self.manager.profile.organization = self.org
        self.manager.profile.save()

    def test_only_operator_sees_firm_admin(self):
        self.client.login(username="mgr", password="pw")
        self.assertEqual(self.client.get(reverse("organization_list")).status_code, 403)
        self.client.login(username="op", password="pw")
        self.assertEqual(self.client.get(reverse("organization_list")).status_code, 200)

    def test_operator_create_and_delete_org_cascades(self):
        self.client.login(username="op", password="pw")
        resp = self.client.post(
            reverse("organization_create"), {"name": "Nová", "is_active": "on"}
        )
        self.assertEqual(resp.status_code, 302)
        org = Organization.objects.get(name="Nová")
        client = Client.objects.create(name="X", organization=org)
        self.client.post(reverse("organization_delete", args=[org.pk]))
        self.assertFalse(Organization.objects.filter(pk=org.pk).exists())
        # CASCADE removed the tenant's client as well.
        self.assertFalse(Client.objects.filter(pk=client.pk).exists())

    def test_operator_assigns_user_to_org(self):
        member = User.objects.create_user("u1", password="pw")
        self.client.login(username="op", password="pw")
        resp = self.client.post(
            reverse("organization_assign_user"),
            {"user": member.pk, "organization": self.org.pk},
        )
        self.assertEqual(resp.status_code, 302)
        member.profile.refresh_from_db()
        self.assertEqual(member.profile.organization, self.org)

    def test_client_isolation_between_orgs(self):
        Client.objects.create(name="Mine", organization=self.org)
        other_org = Organization.objects.create(name="Firma B")
        theirs = Client.objects.create(name="Theirs", organization=other_org)
        self.client.login(username="mgr", password="pw")
        resp = self.client.get(reverse("client_list"))
        self.assertEqual([c.name for c in resp.context["clients"]], ["Mine"])
        # Another firm's client is off-limits even by direct URL.
        resp = self.client.get(reverse("client_detail", args=[theirs.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_project_isolation_between_orgs(self):
        other_org = Organization.objects.create(name="Firma B")
        theirs = Project.objects.create(
            name="TheirP", organization=other_org, created_by=self.manager
        )
        self.client.login(username="mgr", password="pw")
        self.assertEqual(
            self.client.get(reverse("project_detail", args=[theirs.pk])).status_code, 403
        )

    def test_member_cannot_see_stats(self):
        member = User.objects.create_user("mem", password="pw")
        self.client.login(username="mem", password="pw")
        self.assertEqual(self.client.get(reverse("stats")).status_code, 403)

    def test_stats_scoped_for_manager_but_global_for_operator(self):
        Client.objects.create(name="Mine", organization=self.org)
        other_org = Organization.objects.create(name="Firma B")
        Client.objects.create(name="Theirs", organization=other_org)
        # Leads are shared, so the pipeline figure is global for everyone.
        scraper.upsert_lead({
            "name": "L1", "ico": "10000001",
            "url": "https://www.zivefirmy.cz/l1_f1",
        })

        self.client.login(username="mgr", password="pw")
        resp = self.client.get(reverse("stats"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["client_total"], 1)   # own firm only
        self.assertEqual(resp.context["lead_total"], 1)     # shared pool
        self.assertFalse(resp.context["is_operator"])

        self.client.login(username="op", password="pw")
        resp = self.client.get(reverse("stats"))
        self.assertEqual(resp.context["client_total"], 2)   # both firms
        self.assertTrue(resp.context["is_operator"])


class TaskCommentTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Firma A")
        self.manager = User.objects.create_user("mgr", password="pw")
        self.manager.profile.role = Profile.Role.MANAGER
        self.manager.profile.organization = self.org
        self.manager.profile.save()
        self.member = User.objects.create_user("mem", password="pw")
        self.member.profile.organization = self.org
        self.member.profile.save()
        self.project = Project.objects.create(
            name="P", organization=self.org, created_by=self.manager
        )
        Membership.objects.create(project=self.project, user=self.member)
        self.task = Task.objects.create(
            column=self.project.board.columns.first(),
            title="T", created_by=self.manager,
        )

    def test_member_can_add_comment(self):
        self.client.login(username="mem", password="pw")
        resp = self.client.post(
            reverse("task_detail", args=[self.task.pk]), {"body": "Hotovo z 50 %"}
        )
        self.assertEqual(resp.status_code, 302)
        comment = TaskComment.objects.get()
        self.assertEqual(comment.body, "Hotovo z 50 %")
        self.assertEqual(comment.author, self.member)
        self.assertEqual(comment.task, self.task)

    def test_empty_comment_is_rejected(self):
        self.client.login(username="mem", password="pw")
        resp = self.client.post(reverse("task_detail", args=[self.task.pk]), {"body": ""})
        self.assertEqual(resp.status_code, 200)  # re-rendered with errors
        self.assertEqual(TaskComment.objects.count(), 0)

    def test_non_member_cannot_view_or_comment(self):
        outsider = User.objects.create_user("out", password="pw")
        self.client.login(username="out", password="pw")
        resp = self.client.post(
            reverse("task_detail", args=[self.task.pk]), {"body": "x"}
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(TaskComment.objects.count(), 0)
