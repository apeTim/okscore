from django import forms


class CalculatorForm(forms.Form):
    """Калькулятор термина: поле на каждый вход формулы."""

    def __init__(self, inputs, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for i in inputs:
            self.fields[i.name] = forms.FloatField(
                label=i.label, min_value=i.min_value, max_value=i.max_value,
                widget=forms.NumberInput({"step": "any", "class": "form-control"}))
            self.fields[i.name].unit = i.unit
