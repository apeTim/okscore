from django import template

register = template.Library()


@register.filter
def money(value):
    """12345.6 → «12 346 ₽»; None → «—» (показатель не определён)."""
    if value is None:
        return "—"
    return f"{round(value):,} ₽".replace(",", "\u00a0")


@register.filter
def pct(value, digits=1):
    if value is None:
        return "—"
    return f"{value * 100:.{digits}f}%"


@register.filter
def num(value, digits=1):
    if value is None:
        return "—"
    return f"{value:.{digits}f}"


@register.filter
def metric(value, kind):
    """Значение показателя по виду: money · pct · count · ratio · months · text."""
    if kind == "text":
        return value
    if kind == "money":
        return money(value)
    if kind == "pct":
        return pct(value, 1)
    return num(value, {"count": 0, "ratio": 2, "months": 1}[kind])
