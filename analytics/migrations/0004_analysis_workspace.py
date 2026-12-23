"""Анализы переезжают от владельца в рабочее пространство: каждому — личное пространство автора."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def to_personal_workspaces(apps, schema_editor):
    Analysis = apps.get_model("analytics", "Analysis")
    Workspace = apps.get_model("workspaces", "Workspace")
    Membership = apps.get_model("workspaces", "Membership")
    for analysis in Analysis.objects.all():
        membership = Membership.objects.filter(user_id=analysis.owner_id, workspace__personal=True).first()
        if membership is None:
            workspace = Workspace.objects.create(name="Личное", personal=True)
            membership = Membership.objects.create(workspace=workspace, user_id=analysis.owner_id, role="admin")
        analysis.workspace_id = membership.workspace_id
        analysis.created_by_id = analysis.owner_id
        analysis.save(update_fields=["workspace", "created_by"])


class Migration(migrations.Migration):
    dependencies = [
        ("analytics", "0003_payment_period_days"),
        ("workspaces", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="analysis",
            name="workspace",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE, related_name="analyses", to="workspaces.workspace"
            ),
        ),
        migrations.AddField(
            model_name="analysis",
            name="created_by",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="analyses",
                to=settings.AUTH_USER_MODEL, verbose_name="Автор",
            ),
        ),
        migrations.RunPython(to_personal_workspaces, migrations.RunPython.noop),
        migrations.RemoveField(model_name="analysis", name="owner"),
        migrations.AlterField(
            model_name="analysis",
            name="workspace",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE, related_name="analyses", to="workspaces.workspace"
            ),
        ),
    ]
