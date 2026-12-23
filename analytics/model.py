"""Инвестиционная модель: сценарии «что если» и прогноз денежных потоков всего сервиса. Без ИИ, только формулы.

Прогноз по месяцам t = 1..H при постоянных параметрах сценария:
  платящие_t = платящие_{t−1} · (1 − отток) + новые        (старт — платящие на конец анализа)
  поток_t    = платящие_t · ARPU · маржа − новые · CAC − постоянные расходы
  NPV        = −инвестиции + Σ поток_t / (1 + r_мес)^t
IRR — месячная ставка, при которой NPV = 0, в пересчёте на год.
"""

from dataclasses import dataclass, replace

import pandas as pd

from . import metrics

HORIZONS = (12, 24, 36)
TORNADO_STEP = 0.2  # ±20% к каждому параметру
TORNADO_PARAMS = {
    "churn": "Отток",
    "arpu": "ARPU",
    "cac": "CAC",
    "new_per_month": "Новые клиенты в месяц",
    "margin": "Валовая маржа",
    "annual_rate": "Ставка дисконтирования",
}


@dataclass(frozen=True)
class Scenario:
    churn: float  # месячный отток, доля
    arpu: float  # ₽ в месяц на платящего клиента
    cac: float  # ₽ на нового платящего клиента
    new_per_month: float  # новых платящих клиентов в месяц
    margin: float  # валовая маржа, доля
    annual_rate: float  # ставка дисконтирования, доля годовых
    investment: float = 0.0  # ₽ в момент 0
    fixed_costs: float = 0.0  # ₽ в месяц
    horizon: int = 24  # месяцев

    @property
    def monthly_rate(self):
        return metrics.monthly_rate_from_annual(self.annual_rate)


def base_scenario(analysis):
    """Сценарий «как есть» по фактическим данным анализа; None, если данных для модели не хватает."""
    s = analysis.metrics["summary"]
    if s["arpu"] is None or s["churn"] is None or s["cac"] is None:
        return None
    return Scenario(
        churn=s["churn"],
        arpu=s["arpu"],
        cac=s["cac"],
        new_per_month=s["new_customers"] / len(analysis.metrics["monthly"]),
        margin=float(analysis.gross_margin) / 100,
        annual_rate=float(analysis.discount_rate) / 100,
    )


def unit(scenario):
    """Юнит-экономика и вердикт сценария — по тем же формулам, что и отчёт."""
    u = metrics.unit_economics(scenario.arpu, scenario.churn, scenario.margin, scenario.monthly_rate, scenario.cac)
    checks, verdict = metrics.assess(u)
    return {**u, "checks": checks, "verdict": verdict}


def npv(cash_flows, rate):
    """Чистая приведённая стоимость; cash_flows[0] — в момент 0."""
    return sum(cf / (1 + rate) ** t for t, cf in enumerate(cash_flows))


def irr(cash_flows, lo=-0.99, hi=10.0):
    """Месячная IRR методом бисекции; None, если NPV не меняет знак (IRR не определена)."""
    f_lo, f_hi = npv(cash_flows, lo), npv(cash_flows, hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(cash_flows, mid)
        if f_lo * f_mid <= 0:
            hi = mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def forecast(scenario, active_start, month_to):
    """Помесячный прогноз и итоговые показатели проекта."""
    r = scenario.monthly_rate
    first = pd.Period(month_to, freq="M") + 1
    rows, active, cumulative = [], float(active_start), -scenario.investment
    for t in range(1, scenario.horizon + 1):
        active = active * (1 - scenario.churn) + scenario.new_per_month
        mrr = active * scenario.arpu
        gross = mrr * scenario.margin
        marketing = scenario.new_per_month * scenario.cac
        cash_flow = gross - marketing - scenario.fixed_costs
        cumulative += cash_flow / (1 + r) ** t
        rows.append({
            "month": str(first + t - 1), "active": active, "mrr": mrr, "gross": gross,
            "marketing": marketing, "fixed": scenario.fixed_costs, "cash_flow": cash_flow, "cumulative": cumulative,
        })
    flows = [-scenario.investment] + [row["cash_flow"] for row in rows]
    monthly_irr = irr(flows) if scenario.investment > 0 else None
    payback = next((i + 1 for i, row in enumerate(rows) if row["cumulative"] >= 0), None)
    return {
        "rows": rows,
        "npv": npv(flows, r),
        "irr_monthly": monthly_irr,
        "irr_annual": (1 + monthly_irr) ** 12 - 1 if monthly_irr is not None else None,
        "payback_months": payback if scenario.investment > 0 else None,
        "pi": (npv(flows, r) + scenario.investment) / scenario.investment if scenario.investment > 0 else None,
        "steady_active": metrics.div(scenario.new_per_month, scenario.churn),
    }


def tornado(scenario, active_start, month_to):
    """Чувствительность NPV проекта: каждый параметр ±TORNADO_STEP при остальных неизменных."""
    items = []
    for field, label in TORNADO_PARAMS.items():
        value = getattr(scenario, field)
        low = forecast(replace(scenario, **{field: value * (1 - TORNADO_STEP)}), active_start, month_to)["npv"]
        high = forecast(replace(scenario, **{field: value * (1 + TORNADO_STEP)}), active_start, month_to)["npv"]
        items.append({"label": label, "low": low, "high": high})
    return sorted(items, key=lambda item: abs(item["high"] - item["low"]), reverse=True)
