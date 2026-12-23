"""Пространства, роли и приглашения: кто что видит и может."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analytics import metrics
from analytics.models import Analysis
from analytics.tests import PAYMENTS

from .models import Invitation, Membership, Role, Workspace, personal_membership


def make_analysis(workspace, author, name="okgpt"):
    result = metrics.compute(PAYMENTS, date(2025, 1, 1), date(2025, 3, 1), date(2025, 3, 31), 300, 50, 25)
    return Analysis.objects.create(
        workspace=workspace, created_by=author, name=name, source="db:5432/x", month_from=date(2025, 1, 1),
        month_to=date(2025, 3, 1), marketing_spend=300, gross_margin=50, discount_rate=25,
        status=Analysis.Status.DONE, mapping=None, metrics=result,
    )


class WorkspaceTests(TestCase):
    def setUp(self):
        self.admin, self.analyst, self.viewer, self.outsider = (
            User.objects.create_user(name, password="pass-12345") for name in ("admin", "analyst", "viewer", "outsider"))
        self.team = Workspace.objects.create(name="okgpt team")
        for user, role in ((self.admin, Role.ADMIN), (self.analyst, Role.ANALYST), (self.viewer, Role.VIEWER)):
            Membership.objects.create(workspace=self.team, user=user, role=role)
        self.report = make_analysis(self.team, self.admin)

    def as_user(self, user):
        self.client.force_login(user)
        self.client.post(reverse("workspace_switch", args=[self.team.pk]))

    def test_signup_creates_personal_workspace_and_follows_next(self):
        invite = Invitation.objects.create(workspace=self.team, role=Role.VIEWER, created_by=self.admin)
        r = self.client.post(reverse("signup") + f"?next={invite.get_absolute_url()}",
                             {"username": "new", "password1": "Sup3r-secret!", "password2": "Sup3r-secret!",
                              "next": invite.get_absolute_url()})
        self.assertRedirects(r, invite.get_absolute_url())
        self.assertTrue(Membership.objects.filter(user__username="new", workspace__personal=True).exists())

    def test_outsider_cannot_see_team_analysis(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.report.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("analysis_pdf", args=[self.report.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse("analysis_list")), "okgpt")

    def test_team_members_see_team_analyses_not_personal(self):
        make_analysis(personal_membership(self.admin).workspace, self.admin, name="личный черновик")
        self.as_user(self.viewer)
        page = self.client.get(reverse("analysis_list"))
        self.assertContains(page, "okgpt")
        self.assertNotContains(page, "личный черновик")

    def test_viewer_reads_but_cannot_create_or_delete(self):
        self.as_user(self.viewer)
        page = self.client.get(self.report.get_absolute_url())
        self.assertContains(page, 'id="revenue-chart"')
        self.assertContains(page, "data:image/svg+xml")
        self.assertEqual(self.client.get(reverse("analysis_create")).status_code, 403)
        self.assertEqual(self.client.post(reverse("analysis_delete", args=[self.report.pk])).status_code, 403)

    def test_analyst_deletes_only_own(self):
        own = make_analysis(self.team, self.analyst, name="мой")
        self.as_user(self.analyst)
        self.assertEqual(self.client.post(reverse("analysis_delete", args=[self.report.pk])).status_code, 403)
        self.client.post(reverse("analysis_delete", args=[own.pk]))
        self.assertFalse(Analysis.objects.filter(pk=own.pk).exists())

    def test_only_admin_manages_members(self):
        self.as_user(self.analyst)
        self.assertEqual(self.client.post(reverse("invite_create"), {"role": Role.ADMIN}).status_code, 403)
        viewer = Membership.objects.get(user=self.viewer)
        self.assertEqual(self.client.post(reverse("member_role", args=[viewer.pk]), {"role": Role.ADMIN}).status_code, 403)

    def test_invite_is_single_use_and_expires(self):
        self.as_user(self.admin)
        self.client.post(reverse("invite_create"), {"role": Role.ANALYST})
        invite = Invitation.objects.get()
        self.client.force_login(self.outsider)
        self.client.post(invite.get_absolute_url())
        self.assertEqual(Membership.objects.get(user=self.outsider, workspace=self.team).role, Role.ANALYST)

        late = User.objects.create_user("late", password="pass-12345")
        self.client.force_login(late)
        self.assertContains(self.client.post(invite.get_absolute_url()), "больше не действует")
        expired = Invitation.objects.create(workspace=self.team, role=Role.VIEWER)
        Invitation.objects.filter(pk=expired.pk).update(created_at=timezone.now() - timedelta(days=8))
        self.client.post(expired.get_absolute_url())
        self.assertFalse(Membership.objects.filter(user=late, workspace=self.team).exists())

    def test_last_admin_stays(self):
        self.as_user(self.admin)
        me = Membership.objects.get(user=self.admin, workspace=self.team)
        self.client.post(reverse("member_role", args=[me.pk]), {"role": Role.VIEWER})
        self.client.post(reverse("team_leave"))
        me.refresh_from_db()
        self.assertEqual(me.role, Role.ADMIN)

    def test_profile_history_only_in_current_workspaces(self):
        self.as_user(self.admin)
        self.assertContains(self.client.get(reverse("profile")), "okgpt")
        Membership.objects.create(workspace=self.team, user=self.outsider, role=Role.ADMIN)
        Membership.objects.filter(user=self.admin, workspace=self.team).delete()
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(reverse("profile")), "okgpt")

    def test_model_page(self):
        self.as_user(self.viewer)
        url = reverse("analysis_model", args=[self.report.pk])
        page = self.client.get(url)
        self.assertContains(page, "NPV проекта")
        self.assertContains(page, "data:image/svg+xml")
        scenario = self.client.get(url, {"churn_change": -20, "arpu_change": 0, "cac_change": 0, "new_change": 0,
                                         "margin": 50, "rate": 25, "investment": 1000, "fixed_costs": 0, "horizon": 12})
        self.assertAlmostEqual(scenario.context["scenario"].churn, scenario.context["base"].churn * 0.8)
        self.assertIsNotNone(scenario.context["plan"]["irr_annual"])
        self.assertContains(self.client.get(url, {"horizon": 7}), "Выберите корректный вариант")
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_pdf_report(self):
        self.as_user(self.viewer)
        r = self.client.get(reverse("analysis_pdf", args=[self.report.pk]))
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
