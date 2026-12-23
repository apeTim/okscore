"""Весь процесс анализа: база пользователя → агент → единый формат → формулы."""

from datetime import date, timedelta

from django.db import transaction

from . import agent, metrics, source
from .models import Analysis, Payment


def next_month(d):
    return date(d.year + d.month // 12, d.month % 12 + 1, 1)


def run_analysis(analysis, db_url):
    mapping = None
    until = next_month(analysis.month_to)
    try:
        params = source.parse_url(db_url)
        analysis.source = source.display_name(params)
        with source.connect(params) as conn:
            schema = source.describe(conn)
            mapping = agent.map_schema(source.describe_for_agent(conn, schema), analysis.instructions)
            payments = source.extract_payments(conn, schema, mapping, until)
        # Конец данных: конец периода или последняя оплата, если период ещё не закончился (текущий месяц)
        data_end = min(until - timedelta(days=1), max((p[1] for p in payments), default=until))
        result = metrics.compute(
            payments,
            analysis.month_from,
            analysis.month_to,
            data_end,
            marketing_spend=float(analysis.marketing_spend),
            gross_margin_pct=float(analysis.gross_margin),
            discount_rate_pct=float(analysis.discount_rate),
        )
    except (source.SourceError, agent.AgentError, metrics.MetricsError) as e:
        analysis.status = Analysis.Status.FAILED
        analysis.error = str(e)
        analysis.mapping = mapping.model_dump() if mapping else None
        analysis.save()
        return analysis

    with transaction.atomic():
        analysis.status = Analysis.Status.DONE
        analysis.mapping = mapping.model_dump()
        analysis.metrics = result
        analysis.save()
        Payment.objects.bulk_create(
            (Payment(analysis=analysis, customer_id=c, paid_at=d, amount=a, period_days=p) for c, d, a, p in payments),
            batch_size=5000,
        )
    return analysis
