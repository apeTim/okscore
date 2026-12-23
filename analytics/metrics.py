"""Метрики подписочного сервиса по единому формату платежей. Без ИИ, только формулы.

Единый формат: оплата = (клиент, дата, сумма, длительность оплаченного периода в днях).
- Пробная оплата: период не длиннее TRIAL_MAX_DAYS. Считается отдельно, как воронка конверсии.
- Подписочная оплата покрывает дни [дата, дата + период). Клиент активен на конец месяца, если на эту дату
  у него есть оплаченный период (плюс GRACE_DAYS на повторное списание).
- MRR — месячная стоимость подписок активных клиентов: сумма × 30 / длительность периода.
"""

from datetime import timedelta

import numpy as np
import pandas as pd

TRIAL_MAX_DAYS = 7
GRACE_DAYS = 3
CONVERSION_WINDOW_DAYS = 30
DAYS_IN_MONTH = 30
PAYBACK_LIMIT_MONTHS = 12
LTV_CAC_TARGET = 3
COHORT_MONTHS = 13  # месяц привлечения + 12 следующих


class MetricsError(Exception):
    pass


def div(a, b):
    """Деление; None, если знаменатель равен нулю (показатель не определён)."""
    return float(np.divide(a, b)) if b else None


def monthly_rate_from_annual(annual_rate):
    """Месячная ставка, эквивалентная годовой: (1 + r_год)^(1/12) − 1."""
    return float(np.power(1 + annual_rate, 1 / 12) - 1)


def unit_economics(arpu, churn, margin, monthly_rate, cac):
    """Юнит-экономика клиента. None там, где показатель не определён (нет данных или деление на ноль)."""
    margin_per_month = arpu * margin if arpu is not None else None
    ltv = div(margin_per_month, churn) if margin_per_month is not None else None
    # Дисконтированный LTV: сумма маржи клиента по месяцам с учётом оттока и стоимости денег,
    # первая оплата в момент привлечения: Σ m·(1-c)^t / (1+r)^t = m·(1+r)/(r+c)
    dltv = (
        div(margin_per_month * (1 + monthly_rate), monthly_rate + churn)
        if margin_per_month is not None and churn is not None
        else None
    )
    npv = dltv - cac if dltv is not None and cac is not None else None
    return {
        "ltv": ltv,
        "dltv": dltv,
        "npv": npv,
        "ltv_cac": div(ltv, cac) if ltv is not None and cac is not None else None,
        "payback_months": div(cac, margin_per_month) if cac is not None and margin_per_month is not None else None,
    }


def assess(unit):
    """Критерии привлекательности и вердикт по юнит-экономике."""
    npv, ltv_cac, payback = unit["npv"], unit["ltv_cac"], unit["payback_months"]
    checks = [
        {"name": "NPV клиента > 0", "passed": None if npv is None else npv > 0},
        {"name": f"LTV/CAC ≥ {LTV_CAC_TARGET}", "passed": None if ltv_cac is None else ltv_cac >= LTV_CAC_TARGET},
        {"name": f"Окупаемость CAC ≤ {PAYBACK_LIMIT_MONTHS} мес.",
         "passed": None if payback is None else payback <= PAYBACK_LIMIT_MONTHS},
    ]
    if npv is None:
        verdict = "Недостаточно данных"
    elif npv <= 0:
        verdict = "Непривлекательно"
    elif all(c["passed"] for c in checks):
        verdict = "Привлекательно"
    else:
        verdict = "Под вопросом"
    return checks, verdict


def compute(payments, month_from, month_to, data_end, marketing_spend, gross_margin_pct, discount_rate_pct):
    """payments: (customer_id, paid_at, amount, period_days) со всей историей до конца периода.
    data_end: последняя дата, за которую есть данные (снимок незавершённого месяца берём на неё)."""
    df = pd.DataFrame(payments, columns=["customer_id", "paid_at", "amount", "period_days"])
    df["amount"] = df["amount"].astype(float)
    df["start"] = pd.to_datetime(df["paid_at"])
    df["end"] = df["start"] + pd.to_timedelta(df["period_days"] + GRACE_DAYS, unit="D")
    df["trial"] = df["period_days"] <= TRIAL_MAX_DAYS
    df["month"] = df["start"].dt.to_period("M")
    paid, trials = df[~df["trial"]], df[df["trial"]]

    months = pd.period_range(month_from, month_to, freq="M")
    if not df["month"].isin(months).any():
        raise MetricsError("За выбранный период нет ни одной успешной оплаты")
    data_end = pd.Timestamp(data_end)

    def snapshot(m):
        """Активные подписки на конец месяца m: последняя оплата каждого клиента, покрывающая эту дату."""
        day = min(m.end_time.normalize(), data_end)
        covering = paid[(paid["start"] <= day) & (paid["end"] > day)]
        return covering.sort_values("start").groupby("customer_id").last()

    first_paid_month = paid.groupby("customer_id")["month"].min()  # месяц, когда клиент стал платящим
    active = {}
    monthly = []
    for m in months:
        subs = snapshot(m)
        prev = set(snapshot(m - 1).index)
        active[m] = set(subs.index)
        churned = len(prev - active[m])
        mrr = float((subs["amount"] * DAYS_IN_MONTH / subs["period_days"]).sum())
        monthly.append({
            "month": m.strftime("%Y-%m"),
            "mrr": mrr,
            "cash": float(paid.loc[paid["month"] == m, "amount"].sum()),
            "active": len(active[m]),
            "new": int((first_paid_month == m).sum()),
            "churned": churned,
            "prev_active": len(prev),
            "churn_rate": div(churned, len(prev)),
            "arpu": div(mrr, len(active[m])),
            **trial_funnel(trials, paid, m, data_end),
        })

    cohorts = []
    for m in months:
        members = set(first_paid_month[first_paid_month == m].index)
        if not members:
            continue
        horizon = min((months[-1] - m).n + 1, COHORT_MONTHS)
        cohorts.append({
            "month": m.strftime("%Y-%m"),
            "size": len(members),
            "retention": (np.array([len(members & set(snapshot(m + k).index)) for k in range(horizon)])
                          / len(members)).tolist(),
        })

    # Итоги за период: суммы по месяцам массивами numpy
    total = {key: np.sum([r[key] for r in monthly]) for key in (
        "active", "new", "churned", "prev_active", "mrr", "cash", "trial_cash",
        "trials_started", "trials_matured", "trials_converted")}
    new_customers, trials_matured = int(total["new"]), int(total["trials_matured"])
    margin = gross_margin_pct / 100
    monthly_rate = monthly_rate_from_annual(discount_rate_pct / 100)

    arpu = div(total["mrr"], total["active"])
    churn = div(total["churned"], total["prev_active"])
    cac = div(marketing_spend, new_customers)
    unit = unit_economics(arpu, churn, margin, monthly_rate, cac)
    checks, verdict = assess(unit)

    return {
        "summary": {
            "cash_total": float(total["cash"]),
            "trial_cash_total": float(total["trial_cash"]),
            "mrr_last": monthly[-1]["mrr"],
            "active_last": monthly[-1]["active"],
            "new_customers": new_customers,
            "trials_started": int(total["trials_started"]),
            "trials_matured": trials_matured,
            "trial_conversion": div(total["trials_converted"], trials_matured),
            "arpu": arpu,
            "churn": churn,
            "cac": cac,
            **unit,
            "monthly_rate": monthly_rate,
            "data_end": data_end.strftime("%Y-%m-%d"),
        },
        "checks": checks,
        "verdict": verdict,
        "monthly": monthly,
        "cohorts": cohorts,
    }


def trial_funnel(trials, paid, m, data_end):
    """Пробники месяца m: клиенты, чья первая пробная оплата пришлась на m.
    Сконвертировался — оплатил подписку в течение CONVERSION_WINDOW_DAYS после пробной.
    В конверсию берём только пробники, у которых это окно уже закончилось к data_end."""
    window = timedelta(days=CONVERSION_WINDOW_DAYS)
    first_trial = trials.groupby("customer_id")["start"].min()
    started = first_trial[first_trial.dt.to_period("M") == m]
    matured = started[started + window <= data_end]
    paid_after = paid[paid["customer_id"].isin(matured.index)].merge(
        matured.rename("trial_start"), left_on="customer_id", right_index=True
    )
    converted = paid_after[
        (paid_after["start"] >= paid_after["trial_start"]) & (paid_after["start"] <= paid_after["trial_start"] + window)
    ]["customer_id"].nunique()
    return {
        "trial_cash": float(trials.loc[trials["month"] == m, "amount"].sum()),
        "trials_started": len(started),
        "trials_matured": len(matured),
        "trials_converted": converted,
        "trial_conversion": div(converted, len(matured)),
    }
