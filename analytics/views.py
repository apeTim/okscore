from collections import Counter
from dataclasses import asdict

import numpy as np
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from workspaces.models import Membership, current_membership, personal_membership, switch_workspace

from . import methodology, model, report
from .forms import AnalysisForm, CalculatorForm, ScenarioForm
from .models import Analysis
from .pipeline import run_analysis

DEMO_DB_URL = "postgresql://analyst:analyst@demo-db:5432/subscriptions"
VERDICTS = ["Привлекательно", "Под вопросом", "Непривлекательно", "Недостаточно данных"]


def safe_next(request):
    url = request.POST.get("next") or request.GET.get("next")
    return url if url and url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()) else None


def signup(request):
    if request.user.is_authenticated:
        return redirect("analysis_list")
    form = UserCreationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        personal_membership(user)
        login(request, user)
        return redirect(safe_next(request) or "analysis_list")
    for field in form.fields.values():
        field.widget.attrs["class"] = "form-control"
    return render(request, "registration/signup.html", {"form": form, "next": safe_next(request)})


def get_analysis(request, pk):
    """Анализ доступен участникам его пространства; открытие переключает на это пространство."""
    analysis = get_object_or_404(Analysis.objects.select_related("workspace", "created_by"), pk=pk)
    membership = get_object_or_404(Membership, workspace=analysis.workspace, user=request.user)
    switch_workspace(request, membership)
    return analysis, membership


@login_required
def analysis_list(request):
    analyses = current_membership(request).workspace.analyses.select_related("created_by")
    verdicts = Counter(a.metrics["verdict"] for a in analyses if a.status == Analysis.Status.DONE)
    return render(request, "analytics/list.html", {
        "analyses": analyses,
        "verdicts": [(v, verdicts[v]) for v in VERDICTS[:3]],
    })


@login_required
def analysis_create(request):
    membership = current_membership(request)
    if not membership.can_analyze:
        raise PermissionDenied
    form = AnalysisForm(request.POST or None, initial={"gross_margin": 80, "discount_rate": 25})
    if request.method == "POST" and form.is_valid():
        analysis = form.save(commit=False)
        analysis.workspace, analysis.created_by = membership.workspace, request.user
        run_analysis(analysis, form.cleaned_data["db_url"])
        return redirect(analysis)
    demo = DEMO_DB_URL if "demo-db" in settings.SOURCE_DB_ALLOWED_HOSTS else None
    return render(request, "analytics/new.html", {"form": form, "demo_db_url": demo})


@login_required
def analysis_detail(request, pk):
    analysis, membership = get_analysis(request, pk)
    context = {
        "analysis": analysis,
        "can_delete": membership.can_delete(analysis),
        "payments_sample": analysis.payments.all()[:10],
    }
    if analysis.metrics:
        context.update(report.charts(analysis))
        context["kpis"] = report.kpis(analysis.metrics["summary"])
    return render(request, "analytics/detail.html", context)


@login_required
def analysis_pdf(request, pk):
    analysis, _ = get_analysis(request, pk)
    if analysis.status != Analysis.Status.DONE:
        raise PermissionDenied
    response = HttpResponse(report.render_pdf(analysis), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="okscore-{analysis.pk}.pdf"'
    return response


# Строки сравнения «база → сценарий»: (ключ, название, формат, чем больше — тем лучше)
COMPARE = [
    ("arpu", "ARPU", "money", True), ("churn", "Отток в месяц", "pct", False), ("cac", "CAC", "money", False),
    ("new_per_month", "Новых клиентов в месяц", "count", True), ("ltv", "LTV", "money", True),
    ("dltv", "Дисконтированный LTV", "money", True), ("npv", "NPV клиента", "money", True),
    ("ltv_cac", "LTV / CAC", "ratio", True), ("payback_months", "Окупаемость CAC, мес.", "months", False),
]


@login_required
def analysis_model(request, pk):
    """Инвестиционная модель: сценарий «что если», прогноз денежных потоков, NPV/IRR проекта, торнадо."""
    analysis, _ = get_analysis(request, pk)
    if analysis.status != Analysis.Status.DONE:
        raise Http404
    base = model.base_scenario(analysis)
    form = ScenarioForm(request.GET or ScenarioForm.defaults(analysis))
    context = {"analysis": analysis, "form": form, "base": base}
    if base is not None:
        context["sliders"] = [(form["churn_change"], base.churn, "pct"), (form["arpu_change"], base.arpu, "money"),
                              (form["cac_change"], base.cac, "money"), (form["new_change"], base.new_per_month, "count")]
    if base is None or not form.is_valid():
        return render(request, "analytics/model.html", context)

    scenario = form.scenario(base)
    active, month_to = analysis.metrics["summary"]["active_last"], analysis.month_to
    plan = model.forecast(scenario, active, month_to)
    items = model.tornado(scenario, active, month_to)
    base_unit, scenario_unit = model.unit(base), model.unit(scenario)
    before_all, after_all = {**asdict(base), **base_unit}, {**asdict(scenario), **scenario_unit}
    rows = []
    for key, label, fmt, higher_better in COMPARE:
        before, after = before_all[key], after_all[key]
        same = before is None or after is None or np.isclose(after, before, rtol=0, atol=1e-9)
        better = None if same else (after > before) == higher_better
        rows.append({"label": label, "fmt": fmt, "before": before, "after": after, "better": better})
    context.update({
        "scenario": scenario, "plan": plan, "compare": rows,
        "base_verdict": base_unit["verdict"], "scenario_verdict": scenario_unit["verdict"],
        **report.model_charts(analysis.metrics["monthly"], plan, items, scenario),
    })
    return render(request, "analytics/model.html", context)


@login_required
@require_POST
def analysis_delete(request, pk):
    analysis, membership = get_analysis(request, pk)
    if not membership.can_delete(analysis):
        raise PermissionDenied
    analysis.delete()
    return redirect("analysis_list")


@login_required
def profile(request):
    """Профиль: команды пользователя и история всех его анализов в пространствах, где он состоит."""
    history = Analysis.objects.filter(created_by=request.user, workspace__memberships__user=request.user)
    return render(request, "analytics/profile.html", {"history": history.select_related("workspace", "created_by")})


@login_required
def methodology_index(request):
    groups = [(title, [t for t in methodology.TERMS if t.category == key])
              for key, title in methodology.CATEGORIES.items()]
    return render(request, "analytics/methodology.html", {"groups": groups})


@login_required
def methodology_term(request, slug):
    term = methodology.BY_SLUG.get(slug)
    if term is None:
        raise Http404
    form = CalculatorForm(term.inputs, request.GET or {i.name: i.default for i in term.inputs})
    context = {"term": term, "form": form, "category": methodology.CATEGORIES[term.category],
               "related": [methodology.BY_SLUG[s] for s in term.related]}
    if form.is_valid():
        context["result"], context["substitution"] = methodology.calculate(term, form.cleaned_data)
    return render(request, "analytics/term.html", context)
