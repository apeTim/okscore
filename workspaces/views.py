from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import ROLE_HINTS, Invitation, Membership, Role, Workspace, current_membership, switch_workspace


class TeamForm(forms.ModelForm):
    class Meta:
        model = Workspace
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-control", "placeholder": "Например, okgpt"})}


def team_membership(request, admin=False):
    """Текущее пространство, если это команда; для управляющих действий — только админ."""
    membership = current_membership(request)
    if membership.workspace.personal:
        raise Http404
    if admin and not membership.is_admin:
        raise PermissionDenied
    return membership


@login_required
@require_POST
def switch(request, pk):
    switch_workspace(request, get_object_or_404(Membership, workspace_id=pk, user=request.user))
    return redirect("analysis_list")


@login_required
def team_create(request):
    form = TeamForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            workspace = form.save()
            membership = Membership.objects.create(workspace=workspace, user=request.user, role=Role.ADMIN)
        switch_workspace(request, membership)
        messages.success(request, f"Команда «{workspace.name}» создана. Пригласите коллег по ссылке.")
        return redirect("team")
    return render(request, "workspaces/new.html", {"form": form})


@login_required
def team(request):
    membership = team_membership(request)
    workspace = membership.workspace
    invitations = [i for i in workspace.invitations.select_related("created_by") if i.is_active] if membership.is_admin else []
    return render(request, "workspaces/team.html", {
        "members": workspace.memberships.select_related("user"),
        "invitations": invitations,
        "roles": [(value, label, ROLE_HINTS[value]) for value, label in Role.choices],
    })


@login_required
@require_POST
def invite_create(request):
    membership = team_membership(request, admin=True)
    role = request.POST.get("role")
    if role not in Role.values:
        raise PermissionDenied
    Invitation.objects.create(workspace=membership.workspace, role=role, created_by=request.user)
    messages.success(request, "Ссылка-приглашение создана: скопируйте её и отправьте коллеге.")
    return redirect("team")


@login_required
@require_POST
def invite_revoke(request, pk):
    membership = team_membership(request, admin=True)
    get_object_or_404(Invitation, pk=pk, workspace=membership.workspace, accepted_at=None).delete()
    return redirect("team")


@login_required
@require_POST
def member_role(request, pk):
    membership = team_membership(request, admin=True)
    target = get_object_or_404(Membership, pk=pk, workspace=membership.workspace)
    role = request.POST.get("role")
    if role not in Role.values:
        raise PermissionDenied
    if role != Role.ADMIN and target.is_last_admin():
        messages.error(request, "В команде должен остаться хотя бы один админ.")
    else:
        target.role = role
        target.save(update_fields=["role"])
    return redirect("team")


@login_required
@require_POST
def member_remove(request, pk):
    membership = team_membership(request, admin=True)
    target = get_object_or_404(Membership, pk=pk, workspace=membership.workspace)
    if target.is_last_admin():
        messages.error(request, "Нельзя удалить последнего админа команды.")
    else:
        target.delete()
    return redirect("team")


@login_required
@require_POST
def team_leave(request):
    membership = team_membership(request)
    if membership.is_last_admin():
        messages.error(request, "Вы последний админ: сначала назначьте админом кого-то ещё.")
        return redirect("team")
    membership.delete()
    request.session.pop("workspace_id", None)
    messages.success(request, f"Вы вышли из команды «{membership.workspace.name}».")
    return redirect("analysis_list")


@login_required
def invite_accept(request, token):
    invitation = get_object_or_404(Invitation.objects.select_related("workspace"), token=token)
    member = Membership.objects.filter(workspace=invitation.workspace, user=request.user).first()
    if request.method == "POST" and invitation.is_active and not member:
        with transaction.atomic():
            invitation = Invitation.objects.select_for_update().get(pk=invitation.pk)
            if invitation.is_active:
                member = Membership.objects.create(workspace=invitation.workspace, user=request.user, role=invitation.role)
                invitation.accepted_by, invitation.accepted_at = request.user, timezone.now()
                invitation.save(update_fields=["accepted_by", "accepted_at"])
        if member:
            switch_workspace(request, member)
            messages.success(request, f"Добро пожаловать в команду «{invitation.workspace.name}».")
            return redirect("analysis_list")
    return render(request, "workspaces/invite.html", {"invitation": invitation, "member": member})
