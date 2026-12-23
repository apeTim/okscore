from dataclasses import replace

from django import forms

from .models import Analysis

MONTH = forms.DateInput(attrs={"type": "month", "class": "form-control"}, format="%Y-%m")
MAX_MONTHS = 60


class AnalysisForm(forms.ModelForm):
    db_url = forms.CharField(
        label="Ссылка на базу PostgreSQL",
        help_text="Лучше дать пользователя только с правами на чтение. Пароль не сохраняется.",
        widget=forms.TextInput(attrs={"placeholder": "postgresql://user:password@host:5432/dbname", "autocomplete": "off"}),
    )
    month_from = forms.DateField(label="Месяц с", widget=MONTH, input_formats=["%Y-%m"])
    month_to = forms.DateField(label="Месяц по (включительно)", widget=MONTH, input_formats=["%Y-%m"])

    class Meta:
        model = Analysis
        fields = ["name", "db_url", "instructions", "month_from", "month_to", "marketing_spend", "gross_margin", "discount_rate"]
        labels = {"discount_rate": "Ставка, % годовых"}
        help_texts = {
            "marketing_spend": "Все расходы на привлечение за период, для CAC.",
            "gross_margin": "После эквайринга, серверов, поддержки.",
            "discount_rate": "Требуемая доходность инвестора.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["instructions"].widget.attrs["rows"] = 2
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")

    def clean(self):
        data = super().clean()
        start, end = data.get("month_from"), data.get("month_to")
        if start and end:
            if end < start:
                self.add_error("month_to", "Конец периода раньше начала")
            elif (end.year - start.year) * 12 + end.month - start.month >= MAX_MONTHS:
                self.add_error("month_to", f"Период не длиннее {MAX_MONTHS} месяцев")
        return data



class ScenarioForm(forms.Form):
    """Сценарий «что если»: изменения к фактическим параметрам анализа и параметры прогноза проекта."""

    SLIDER = {"type": "range", "min": -50, "max": 50, "step": 5, "class": "form-range"}

    churn_change = forms.IntegerField(label="Отток", min_value=-50, max_value=50, widget=forms.NumberInput(SLIDER))
    arpu_change = forms.IntegerField(label="ARPU", min_value=-50, max_value=50, widget=forms.NumberInput(SLIDER))
    cac_change = forms.IntegerField(label="CAC", min_value=-50, max_value=50, widget=forms.NumberInput(SLIDER))
    new_change = forms.IntegerField(label="Новые клиенты в месяц", min_value=-50, max_value=50,
                                    widget=forms.NumberInput(SLIDER))
    margin = forms.DecimalField(label="Валовая маржа, %", min_value=0, max_value=100, decimal_places=2)
    rate = forms.DecimalField(label="Ставка, % годовых", min_value=0, max_value=100, decimal_places=2)
    investment = forms.DecimalField(label="Инвестиции сейчас, ₽", min_value=0, decimal_places=2,
                                    help_text="Вложение инвестора в момент 0 — для IRR и срока окупаемости.")
    fixed_costs = forms.DecimalField(label="Постоянные расходы, ₽/мес", min_value=0, decimal_places=2,
                                     help_text="Зарплаты, офис, серверы — то, что не зависит от числа клиентов.")
    horizon = forms.TypedChoiceField(label="Горизонт прогноза", coerce=int,
                                     choices=[(h, f"{h} мес.") for h in (12, 24, 36)])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs.setdefault("class", "form-select" if name == "horizon" else "form-control")

    @staticmethod
    def defaults(analysis):
        return {"churn_change": 0, "arpu_change": 0, "cac_change": 0, "new_change": 0,
                "margin": analysis.gross_margin.normalize(), "rate": analysis.discount_rate.normalize(),
                "investment": 0, "fixed_costs": 0, "horizon": 24}

    def scenario(self, base):
        d = self.cleaned_data
        return replace(
            base,
            churn=base.churn * (1 + d["churn_change"] / 100),
            arpu=base.arpu * (1 + d["arpu_change"] / 100),
            cac=base.cac * (1 + d["cac_change"] / 100),
            new_per_month=base.new_per_month * (1 + d["new_change"] / 100),
            margin=float(d["margin"]) / 100,
            annual_rate=float(d["rate"]) / 100,
            investment=float(d["investment"]),
            fixed_costs=float(d["fixed_costs"]),
            horizon=d["horizon"],
        )


class CalculatorForm(forms.Form):
    """Калькулятор термина методологии: поле на каждый вход формулы."""

    def __init__(self, inputs, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for i in inputs:
            self.fields[i.name] = forms.FloatField(
                label=i.label, min_value=i.min_value, max_value=i.max_value,
                widget=forms.NumberInput({"step": "any", "class": "form-control"}))
            self.fields[i.name].unit = i.unit
