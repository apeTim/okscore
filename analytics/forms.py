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

