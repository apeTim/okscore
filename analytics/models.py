from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.urls import reverse


class Analysis(models.Model):
    class Status(models.TextChoices):
        DONE = "done", "Готово"
        FAILED = "failed", "Ошибка"

    workspace = models.ForeignKey("workspaces.Workspace", on_delete=models.CASCADE, related_name="analyses")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="analyses", verbose_name="Автор"
    )
    name = models.CharField("Название", max_length=100)
    source = models.CharField("Источник", max_length=255)  # host:port/db, без логина и пароля
    instructions = models.TextField(
        "Что анализировать",
        blank=True,
        help_text="Необязательно. Например: «только проект okgpt». Агент превратит это в фильтры.",
    )
    month_from = models.DateField("Месяц с")  # первое число месяца
    month_to = models.DateField("Месяц по")  # первое число месяца, включительно
    marketing_spend = models.DecimalField(
        "Маркетинг за период, ₽", max_digits=14, decimal_places=2, validators=[MinValueValidator(0)]
    )
    gross_margin = models.DecimalField(
        "Валовая маржа, %", max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(100)]
    )
    discount_rate = models.DecimalField(
        "Ставка дисконтирования, % годовых",
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    status = models.CharField(max_length=10, choices=Status.choices)
    mapping = models.JSONField(null=True, blank=True)
    metrics = models.JSONField(null=True, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "анализ"
        verbose_name_plural = "анализы"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("analysis_detail", args=[self.pk])


class Payment(models.Model):
    """Единый формат: одна успешная оплата клиента и длительность оплаченного ею периода."""

    analysis = models.ForeignKey(Analysis, on_delete=models.CASCADE, related_name="payments")
    customer_id = models.CharField(max_length=255)
    paid_at = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    period_days = models.PositiveIntegerField()  # длительность оплаченного периода

    class Meta:
        ordering = ["paid_at"]
