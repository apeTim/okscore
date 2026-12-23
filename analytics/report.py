"""PDF-отчёт: тот же расчёт, свёрстанный для печати. Графики рисует matplotlib, страницы собирает WeasyPrint."""

import base64
import io

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from django.template.loader import render_to_string  # noqa: E402
from django.utils import timezone  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402
from weasyprint import HTML  # noqa: E402

from .templatetags.fmt import money, num, pct  # noqa: E402

BLUE, GREEN, RED, GRID, TEXT = "#066fd1", "#2fb344", "#d63939", "#e6e7e9", "#667382"
thousands = FuncFormatter(lambda v, _: f"{v:,.0f}".replace(",", " "))


def kpis(s):
    """Карточки показателей: (название, значение, пояснение, иконка, цвет) — общие для страницы и PDF."""
    npv_ok = s["npv"] is not None and s["npv"] > 0
    return [
        ("NPV одного клиента", money(s["npv"]), "дисконтированный LTV − CAC", "coin", "green" if npv_ok else "red"),
        ("LTV / CAC", num(s["ltv_cac"], 2), "ориентир ≥ 3", "scale", "purple"),
        ("Окупаемость CAC", f"{num(s['payback_months'], 1)} мес.", "ориентир ≤ 12 мес.", "hourglass", "orange"),
        ("Отток (churn)", pct(s["churn"], 2), "в месяц, средний за период", "trending-down", "red"),
        ("ARPU", money(s["arpu"]), "MRR на платящего клиента", "user-dollar", "blue"),
        ("CAC", money(s["cac"]), f"{s['new_customers']} новых платящих клиентов", "target-arrow", "cyan"),
        ("LTV · дисконтированный", f"{money(s['ltv'])} · {money(s['dltv'])}", "маржинальный доход с клиента", "pig-money", "teal"),
        ("MRR на конец периода", money(s["mrr_last"]), f"{s['active_last']} платящих · поступления {money(s['cash_total'])}",
         "chart-bar", "indigo"),
    ]


def chart_data(monthly):
    return {
        "months": [r["month"] for r in monthly],
        "mrr": [r["mrr"] for r in monthly],
        "active": [r["active"] for r in monthly],
        "churn": [None if r["churn_rate"] is None else float(np.round(r["churn_rate"] * 100, 2)) for r in monthly],
    }


def style(ax):
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=TEXT, labelsize=8, length=0)


def svg(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="svg", bbox_inches="tight")
    plt.close(fig)
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode()


def revenue_chart(d):
    fig, ax = plt.subplots(figsize=(5.2, 3.0))
    ax.bar(d["months"], d["mrr"], color=BLUE, alpha=0.85, width=0.6, label="MRR, ₽")
    ax.yaxis.set_major_formatter(thousands)
    style(ax)
    ax2 = ax.twinx()
    ax2.plot(d["months"], d["active"], color=GREEN, marker="o", markersize=4, linewidth=2, label="Платящих клиентов")
    style(ax2)
    ax2.grid(False)
    ax2.set_ylim(bottom=0)
    handles = ax.get_legend_handles_labels()[0] + ax2.get_legend_handles_labels()[0]
    ax.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False, fontsize=8, labelcolor=TEXT)
    return svg(fig)


def churn_chart(d):
    points = [(m, c) for m, c in zip(d["months"], d["churn"]) if c is not None]
    fig, ax = plt.subplots(figsize=(5.2, 3.0))
    ax.plot([m for m, _ in points], [c for _, c in points], color=RED, marker="o", markersize=4, linewidth=2)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.set_ylim(bottom=0)
    style(ax)
    return svg(fig)


def charts(analysis):
    """Графики matplotlib (SVG data URI) — одни и те же на странице отчёта и в PDF."""
    d = chart_data(analysis.metrics["monthly"])
    return {"revenue_chart": revenue_chart(d), "churn_chart": churn_chart(d)}


def forecast_chart(history, plan):
    """Факт и прогноз MRR (столбцы) и платящих клиентов (линия)."""
    months = [r["month"] for r in history] + [r["month"] for r in plan["rows"]]
    mrr = [r["mrr"] for r in history] + [r["mrr"] for r in plan["rows"]]
    active = [r["active"] for r in history] + [r["active"] for r in plan["rows"]]
    x = range(len(months))
    fig, ax = plt.subplots(figsize=(10, 3.2))
    colors = [BLUE] * len(history) + ["#9ec5f0"] * len(plan["rows"])
    ax.bar(x, mrr, color=colors, width=0.7)
    ax.axvline(len(history) - 0.5, color=TEXT, linestyle="--", linewidth=1)
    ax.text(len(history) - 0.3, 0.98, "прогноз →", color=TEXT, fontsize=8, va="top", transform=ax.get_xaxis_transform())
    ax.yaxis.set_major_formatter(thousands)
    ax.set_xticks(list(x)[::3], months[::3])
    style(ax)
    ax2 = ax.twinx()
    ax2.plot(x, active, color=GREEN, linewidth=2)
    ax2.set_ylim(bottom=0)
    style(ax2)
    ax2.grid(False)
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=BLUE), plt.Rectangle((0, 0), 1, 1, color="#9ec5f0"),
                       plt.Line2D([], [], color=GREEN, linewidth=2)],
              labels=["MRR факт, ₽", "MRR прогноз, ₽", "Платящих клиентов"],
              loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, frameon=False, fontsize=8, labelcolor=TEXT)
    return svg(fig)


def cash_chart(plan, investment):
    """Денежный поток по месяцам (столбцы) и накопленный дисконтированный поток (линия) — видно окупаемость."""
    rows = plan["rows"]
    x = range(len(rows) + 1)
    flows = [-investment] + [r["cash_flow"] for r in rows]
    cumulative = [-investment] + [r["cumulative"] for r in rows]
    fig, ax = plt.subplots(figsize=(10, 3.2))
    ax.bar(x, flows, color=[GREEN if f >= 0 else RED for f in flows], alpha=0.75, width=0.7, label="Поток месяца, ₽")
    ax.plot(x, cumulative, color="#4263eb", linewidth=2.2, label="Накопленный дисконтированный, ₽")
    ax.axhline(0, color=TEXT, linewidth=0.8)
    ax.yaxis.set_major_formatter(thousands)
    labels = ["0"] + [r["month"] for r in rows]
    ax.set_xticks(list(x)[::3], labels[::3])
    style(ax)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False, fontsize=8, labelcolor=TEXT)
    return svg(fig)


def tornado_chart(items, base_npv):
    """Торнадо: насколько меняется NPV проекта при ±20% к каждому параметру."""
    fig, ax = plt.subplots(figsize=(6.4, 0.5 * len(items) + 0.6))
    for i, item in enumerate(reversed(items)):
        for value, sign in ((item["low"], "−20%"), (item["high"], "+20%")):
            ax.barh(i, value - base_npv, left=base_npv, color=GREEN if value >= base_npv else RED, alpha=0.8, height=0.6)
            ax.text(value, i, f" {sign} ", va="center", fontsize=8, color=TEXT,
                    ha="left" if value >= base_npv else "right")
    ax.axvline(base_npv, color=TEXT, linewidth=1)
    ax.set_yticks(range(len(items)), [item["label"] for item in reversed(items)])
    ax.xaxis.set_major_formatter(thousands)
    style(ax)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.grid(axis="y", visible=False)
    ax.margins(x=0.12)
    ax.tick_params(axis="y", labelsize=9)
    return svg(fig)


def model_charts(history, plan, items, scenario):
    return {
        "forecast_chart": forecast_chart(history, plan),
        "cash_chart": cash_chart(plan, scenario.investment),
        "tornado_chart": tornado_chart(items, plan["npv"]),
    }


def render_pdf(analysis):
    html = render_to_string("analytics/report_pdf.html", {
        "analysis": analysis,
        "kpis": kpis(analysis.metrics["summary"]),
        **charts(analysis),
        "generated_at": timezone.localtime(),
    })
    return HTML(string=html).write_pdf()
