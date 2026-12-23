"""Инвестиционная модель: сценарии «что если» и прогноз денежных потоков всего сервиса. Без ИИ, только формулы.

Прогноз по месяцам t = 1..H при постоянных параметрах сценария (всё — массивами numpy):
  платящие_t = платящие_{t−1} · (1 − отток) + новые        (старт — платящие на конец анализа)
             = платящие_0 · (1 − отток)^t + новые · Σ_{k<t} (1 − отток)^k
  поток_t    = платящие_t · ARPU · маржа − новые · CAC − постоянные расходы
  NPV        = −инвестиции + Σ поток_t / (1 + r_мес)^t
IRR — месячная ставка, при которой NPV = 0, в пересчёте на год.
"""

from dataclasses import dataclass, replace

import numpy as np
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
        new_per_month=float(np.mean([row["new"] for row in analysis.metrics["monthly"]])),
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
    flows = np.asarray(cash_flows, dtype=float)
    return float(flows @ np.power(1 + rate, -np.arange(flows.size)))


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
    t = np.arange(1, scenario.horizon + 1)
    keep = 1 - scenario.churn
    active = active_start * np.power(keep, t) + scenario.new_per_month * np.cumsum(np.power(keep, t - 1))
    mrr = active * scenario.arpu
    gross = mrr * scenario.margin
    marketing = np.full(t.size, scenario.new_per_month * scenario.cac)
    fixed = np.full(t.size, scenario.fixed_costs)
    cash_flow = gross - marketing - fixed
    cumulative = -scenario.investment + np.cumsum(cash_flow * np.power(1 + scenario.monthly_rate, -t))
    months = pd.period_range(pd.Period(month_to, freq="M") + 1, periods=t.size, freq="M").strftime("%Y-%m")

    rows = [
        {"month": month, "active": a, "mrr": r, "gross": g, "marketing": mk, "fixed": f, "cash_flow": cf, "cumulative": cu}
        for month, a, r, g, mk, f, cf, cu in zip(months, *(x.tolist() for x in
                                                      (active, mrr, gross, marketing, fixed, cash_flow, cumulative)))
    ]
    flows = np.concatenate(([-scenario.investment], cash_flow))
    total = npv(flows, scenario.monthly_rate)
    invested = scenario.investment > 0
    monthly_irr = irr(flows) if invested else None
    paid_back = np.flatnonzero(cumulative >= 0)
    return {
        "rows": rows,
        "npv": total,
        "irr_monthly": monthly_irr,
        "irr_annual": float(np.power(1 + monthly_irr, 12) - 1) if monthly_irr is not None else None,
        "payback_months": int(paid_back[0]) + 1 if invested and paid_back.size else None,
        "pi": (total + scenario.investment) / scenario.investment if invested else None,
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
