from django.contrib import admin

from .models import Analysis


@admin.register(Analysis)
class AnalysisAdmin(admin.ModelAdmin):
    list_display = ["name", "workspace", "created_by", "source", "month_from", "month_to", "status", "created_at"]
    list_filter = ["status"]
