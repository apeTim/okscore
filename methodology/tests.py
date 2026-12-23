from django.contrib.auth.models import User
from django.test import TestCase

from analytics import metrics

from . import terms


class MethodologyTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user("reader"))

    def test_every_term_opens_with_default_calculation(self):
        self.assertEqual(self.client.get("/methodology/").status_code, 200)
        for term in terms.TERMS:
            response = self.client.get(f"/methodology/{term.slug}/")
            self.assertEqual(response.status_code, 200, term.slug)
            self.assertIsNotNone(response.context["result"], term.slug)

    def test_calculator_uses_report_formulas(self):
        response = self.client.get("/methodology/ltv/", {"arpu": 500, "margin": 80, "churn": 10})
        self.assertAlmostEqual(response.context["result"], metrics.unit_economics(500, 0.1, 0.8, 0, None)["ltv"])
        self.assertContains(response, "4\u00a0000 ₽")
        irr = terms.calculate(terms.BY_SLUG["irr"], {"investment": 100, "cash_flow": 60, "months": 2})[0]
        self.assertAlmostEqual(irr, (1 + 0.130662) ** 12 - 1, places=3)

    def test_invalid_input_and_unknown_term(self):
        response = self.client.get("/methodology/churn/", {"churned": "abc", "prev_active": 0})
        self.assertNotIn("result", response.context)
        self.assertContains(response, "Введите число")
        self.assertEqual(self.client.get("/methodology/nope/").status_code, 404)

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get("/methodology/").status_code, 302)
