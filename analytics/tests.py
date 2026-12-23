"""Проверка формул на маленьких примерах, посчитанных вручную, и защиты подключения."""

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase, override_settings

from . import metrics, source
from .agent import Filter, Mapping, Period

M = 30  # месячный тариф

# A платит в янв, фев, мар; B — в янв, фев (ушёл в марте); C — в фев, мар.
PAYMENTS = [
    ("A", date(2025, 1, 5), Decimal(100), M), ("A", date(2025, 2, 5), Decimal(100), M),
    ("A", date(2025, 3, 5), Decimal(100), M),
    ("B", date(2025, 1, 9), Decimal(100), M), ("B", date(2025, 2, 9), Decimal(100), M),
    ("C", date(2025, 2, 1), Decimal(200), M), ("C", date(2025, 3, 1), Decimal(200), M),
]


def run(payments=PAYMENTS, discount_rate=0, data_end=date(2025, 3, 31)):
    return metrics.compute(payments, date(2025, 1, 1), date(2025, 3, 1), data_end, 300, 50, discount_rate)


class MetricsTests(SimpleTestCase):
    def test_monthly(self):
        jan, feb, mar = run()["monthly"]
        self.assertEqual((jan["active"], jan["new"], jan["mrr"], jan["churn_rate"]), (2, 2, 200, None))
        self.assertEqual((feb["active"], feb["new"], feb["mrr"], feb["churn_rate"]), (3, 1, 400, 0))
        self.assertEqual((mar["active"], mar["new"], mar["churned"]), (2, 0, 1))
        self.assertAlmostEqual(mar["churn_rate"], 1 / 3)

    def test_summary(self):
        s = run()["summary"]
        self.assertAlmostEqual(s["arpu"], 900 / 7)  # 900 ₽ MRR за 7 клиенто-месяцев
        self.assertAlmostEqual(s["churn"], 1 / 5)  # 1 ушедший из 2 + 3 активных на конец предыдущих месяцев
        self.assertAlmostEqual(s["cac"], 100)  # 300 ₽ / 3 новых
        self.assertAlmostEqual(s["ltv"], 900 / 7 * 0.5 / 0.2)
        self.assertAlmostEqual(s["dltv"], s["ltv"])  # при нулевой ставке дисконтирования
        self.assertAlmostEqual(s["npv"], s["ltv"] - 100)
        self.assertAlmostEqual(s["payback_months"], 100 / (900 / 7 * 0.5))

    def test_discounted_ltv_matches_explicit_sum(self):
        s = run(discount_rate=12)["summary"]
        r, c, m = s["monthly_rate"], s["churn"], s["arpu"] * 0.5
        explicit = sum(m * (1 - c) ** t / (1 + r) ** t for t in range(2000))
        self.assertAlmostEqual(s["dltv"], explicit, places=6)
        self.assertLess(s["dltv"], s["ltv"])

    def test_cohorts(self):
        jan, feb = run()["cohorts"]
        self.assertEqual((jan["size"], jan["retention"]), (2, [1, 1, 0.5]))
        self.assertEqual((feb["size"], feb["retention"]), (1, [1, 1]))

    def test_annual_plan_is_active_all_year_with_monthly_mrr(self):
        jan, feb, mar = run([("Y", date(2025, 1, 10), Decimal(3650), 365)])["monthly"]
        self.assertEqual([r["active"] for r in (jan, feb, mar)], [1, 1, 1])
        self.assertEqual([r["churned"] for r in (jan, feb, mar)], [0, 0, 0])
        self.assertAlmostEqual(mar["mrr"], 3650 * 30 / 365)  # 300 ₽ в месяц, а не 3650 в январе

    def test_trials_are_a_separate_funnel(self):
        payments = [
            ("T1", date(2025, 1, 10), Decimal(1), 1), ("T1", date(2025, 1, 11), Decimal(100), M),  # сконвертировался
            ("T2", date(2025, 1, 20), Decimal(1), 1),  # не сконвертировался
            ("T3", date(2025, 3, 25), Decimal(1), 1),  # окно конверсии ещё не закончилось
        ]
        jan, feb, mar = run(payments)["monthly"]
        self.assertEqual((jan["trials_started"], jan["trials_matured"], jan["trials_converted"]), (2, 2, 1))
        self.assertEqual(jan["trial_conversion"], 0.5)
        self.assertEqual((mar["trials_started"], mar["trials_matured"]), (1, 0))
        self.assertEqual((jan["active"], jan["new"], jan["mrr"]), (1, 1, 100))  # пробники не платящие клиенты
        self.assertEqual(jan["trial_cash"], 2)

    def test_incomplete_month_snapshot_uses_data_end(self):
        # Данные до 20 марта: B ещё в льготном окне (9 фев + 30 + 3 дня = 14 мар) — уже нет, ушёл
        mar = run(data_end=date(2025, 3, 20))["monthly"][2]
        self.assertEqual(mar["churned"], 1)
        # Данные до 10 марта: B ещё оплачен, оттока пока нет
        mar = run(data_end=date(2025, 3, 10))["monthly"][2]
        self.assertEqual(mar["churned"], 0)

    def test_empty_period(self):
        with self.assertRaises(metrics.MetricsError):
            metrics.compute(PAYMENTS, date(2024, 1, 1), date(2024, 6, 1), date(2024, 6, 30), 0, 50, 0)


class PeriodTests(SimpleTestCase):
    def test_iso_and_numbers(self):
        cases = [("P30D", "iso8601", 30), ("P1M", "iso8601", 30), ("P1Y", "iso8601", 365), ("P1W", "iso8601", 7),
                 ("P365D", "iso8601", 365), ("PT1H", "iso8601", 1), ("P1DT12H", "iso8601", 2), ("P0D", "iso8601", 0),
                 ("14", "days", 14), ("3", "months", 90), (None, "iso8601", 30)]
        for value, unit, days in cases:
            with self.subTest(value=value):
                self.assertEqual(source.period_days(value, unit), days)

    def test_garbage_fails(self):
        for value, unit in [("month", "iso8601"), ("P", "iso8601"), ("P1DT", "iso8601"), ("1.5", "days")]:
            with self.subTest(value=value), self.assertRaises(source.SourceError):
                source.period_days(value, unit)


class SourceTests(SimpleTestCase):
    def test_rejects_non_postgres_url(self):
        with self.assertRaises(source.SourceError):
            source.parse_url("mysql://u:p@example.com/db")

    def test_parse_url_hides_password_in_display(self):
        params = source.parse_url("postgresql://user:p%40ss@db.example.com:6543/shop")
        self.assertEqual(params["password"], "p@ss")
        self.assertEqual(source.display_name(params), "db.example.com:6543/shop")

    def test_blocks_internal_addresses(self):
        for host in ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "localhost"]:
            with self.subTest(host=host), self.assertRaises(source.SourceError):
                source.resolve_host(host, 5432)

    @override_settings(SOURCE_DB_ALLOWED_HOSTS=["localhost"])
    def test_allowlisted_host(self):
        self.assertTrue(source.resolve_host("localhost", 5432))

    def test_rejects_unknown_columns_from_agent(self):
        schema = {("public", "pay"): {"user_id": "integer", "ts": "date", "sum": "numeric"}}
        with self.assertRaises(source.SourceError):
            source.extract_payments(None, schema, mapping(amount_column="sum; DROP TABLE pay"), date(2025, 1, 1))

    def test_joined_column_needs_link(self):
        schema = {("public", "pay"): {"user_id": "integer", "ts": "date", "sum": "numeric"},
                  ("public", "plans"): {"id": "integer", "project": "text"}}
        broken = mapping(filters=[make_filter(table="plans", column="project", values=["okgpt"])])
        with self.assertRaises(source.SourceError):
            source.extract_payments(None, schema, broken, date(2025, 1, 1))


def make_filter(**overrides):
    fields = dict(table_schema="public", table="pay", column="status", values=["paid"],
                  payments_column=None, ref_column=None, reason="")
    return Filter(**(fields | overrides))


def mapping(**overrides):
    fields = dict(suitable=True, table_schema="public", table="pay", customer_column="user_id", date_column="ts",
                  amount_column="sum", amount_divisor=1, filters=[], period=None, reasoning="")
    return Mapping(**(fields | overrides))


@override_settings(SOURCE_DB_ALLOWED_HOSTS=["demo-db"])
class DemoDatabaseTests(SimpleTestCase):
    """Интеграционный тест на демо-базе из docker-compose: реальные SQL-запросы с фильтрами и длительностью."""

    PERIOD = Period(table_schema="public", table="plans", column="period_days", payments_column="plan_id",
                    ref_column="id", unit="days")
    SUCCEEDED = make_filter(table="transactions", column="state", values=["succeeded"])

    def extract(self, filters, period=None):
        params = source.parse_url("postgresql://analyst:analyst@demo-db:5432/subscriptions")
        with source.connect(params) as conn:
            schema = source.describe(conn)
            m = Mapping(suitable=True, table_schema="public", table="transactions",
                        customer_column="client_id", date_column="created_at", amount_column="amount_kopecks",
                        amount_divisor=100, filters=filters, period=period, reasoning="")
            return source.extract_payments(conn, schema, m, date(2026, 12, 1)), source.describe_for_agent(conn, schema)

    def test_direct_and_joined_filters(self):
        premium = make_filter(table="plans", column="title", values=["Премиум"], payments_column="plan_id", ref_column="id")
        all_paid, _ = self.extract([self.SUCCEEDED])
        premium_paid, _ = self.extract([self.SUCCEEDED, premium])
        self.assertGreater(len(all_paid), len(premium_paid))
        self.assertEqual({amount for _, _, amount, _ in premium_paid}, {Decimal("999.00")})

    def test_period_from_joined_table(self):
        rows, _ = self.extract([self.SUCCEEDED], self.PERIOD)
        self.assertEqual({(amount, days) for _, _, amount, days in rows},
                         {(Decimal("1.00"), 1), (Decimal("499.00"), 30), (Decimal("999.00"), 30)})

    def test_recovers_known_parameters(self):
        """Валидация: на синтетике с известными параметрами формулы восстанавливают их."""
        rows, _ = self.extract([self.SUCCEEDED], self.PERIOD)
        s = metrics.compute(rows, date(2025, 3, 1), date(2026, 10, 1), date(2026, 10, 31), 0, 80, 25)["summary"]
        self.assertAlmostEqual(s["churn"], 0.07, delta=0.01)
        self.assertAlmostEqual(s["trial_conversion"], 0.40, delta=0.03)
        self.assertAlmostEqual(s["arpu"], 0.7 * 499 + 0.3 * 999, delta=15)

    def test_agent_sees_values_but_not_personal_data(self):
        _, text = self.extract([])
        self.assertIn("succeeded", text)  # статусы оплат
        self.assertIn("declined", text)
        self.assertNotIn("@example.com", text)  # email клиентов уникальны и агенту не уходят
