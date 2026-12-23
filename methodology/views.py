from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render

from . import terms
from .forms import CalculatorForm


@login_required
def index(request):
    groups = [(title, [t for t in terms.TERMS if t.category == key]) for key, title in terms.CATEGORIES.items()]
    return render(request, "methodology/index.html", {"groups": groups})


@login_required
def term(request, slug):
    term = terms.BY_SLUG.get(slug)
    if term is None:
        raise Http404
    form = CalculatorForm(term.inputs, request.GET or {i.name: i.default for i in term.inputs})
    context = {"term": term, "form": form, "category": terms.CATEGORIES[term.category],
               "related": [terms.BY_SLUG[s] for s in term.related]}
    if form.is_valid():
        context["result"], context["substitution"] = terms.calculate(term, form.cleaned_data)
    return render(request, "methodology/term.html", context)
