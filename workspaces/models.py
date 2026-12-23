"""Рабочие пространства: у каждого пользователя личное, плюс команды с ролями и приглашениями."""

import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone

INVITE_TTL = timedelta(days=7)


def new_token():
    return secrets.token_urlsafe(24)


class Role(models.TextChoices):
    ADMIN = "admin", "Админ"
    ANALYST = "analyst", "Аналитик"
    VIEWER = "viewer", "Наблюдатель"


ROLE_HINTS = {
    Role.ADMIN: "Всё, включая участников, роли и приглашения",
    Role.ANALYST: "Запускает анализы и удаляет свои",
    Role.VIEWER: "Только смотрит отчёты и скачивает PDF",
}


class Workspace(models.Model):
    name = models.CharField("Название", max_length=80)
    personal = models.BooleanField(default=False)  # личное пространство пользователя, без участников
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, through="Membership", related_name="workspaces")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "пространство"
        verbose_name_plural = "пространства"

    def __str__(self):
        return self.name

    @property
    def initials(self):
        return "".join(word[0] for word in self.name.split()[:2]).upper()


class Membership(models.Model):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField("Роль", max_length=10, choices=Role.choices)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["joined_at"]
        constraints = [models.UniqueConstraint(fields=["workspace", "user"], name="unique_membership")]

    @property
    def is_admin(self):
        return self.role == Role.ADMIN

    @property
    def can_analyze(self):
        return self.role in (Role.ADMIN, Role.ANALYST)

    def can_delete(self, analysis):
        return self.is_admin or (self.can_analyze and analysis.created_by_id == self.user_id)

    def is_last_admin(self):
        others = self.workspace.memberships.filter(role=Role.ADMIN).exclude(pk=self.pk)
        return self.is_admin and not others.exists()


class Invitation(models.Model):
    """Одноразовая ссылка-приглашение в команду с заданной ролью; живёт INVITE_TTL."""

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="invitations")
    role = models.CharField("Роль", max_length=10, choices=Role.choices)
    token = models.CharField(max_length=64, unique=True, default=new_token)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    accepted_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def expires_at(self):
        return self.created_at + INVITE_TTL

    @property
    def is_active(self):
        return self.accepted_at is None and timezone.now() < self.expires_at

    def get_absolute_url(self):
        return reverse("invite_accept", args=[self.token])


def personal_membership(user):
    """Личное пространство пользователя; создаётся при первом обращении (регистрация, старые аккаунты, админы)."""
    membership = user.memberships.select_related("workspace").filter(workspace__personal=True).first()
    if membership:
        return membership
    with transaction.atomic():
        workspace = Workspace.objects.create(name="Личное", personal=True)
        return Membership.objects.create(workspace=workspace, user=user, role=Role.ADMIN)


def current_membership(request):
    """Пространство, выбранное в переключателе (хранится в сессии); по умолчанию личное."""
    if not hasattr(request, "_membership"):
        chosen = request.user.memberships.select_related("workspace").filter(workspace_id=request.session.get("workspace_id"))
        request._membership = chosen.first() or personal_membership(request.user)
    return request._membership


def switch_workspace(request, membership):
    request.session["workspace_id"] = membership.workspace_id
    request._membership = membership
