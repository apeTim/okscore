from .models import current_membership


def workspace(request):
    """Текущее пространство и список всех пространств пользователя — для переключателя в меню."""
    if not request.user.is_authenticated:
        return {}
    return {
        "membership": current_membership(request),
        "memberships": request.user.memberships.select_related("workspace").order_by("-workspace__personal", "workspace__name"),
    }
