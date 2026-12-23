"""AI-агент: смотрит на схему чужой базы и говорит, где в ней лежат оплаты и как их отфильтровать.

Агент не пишет SQL и не считает метрики. Он возвращает только маппинг таблиц на единый формат
и фильтры (статус оплаты, пожелание пользователя). Запрос строит и проверяет наш код
(source.extract_payments). Модель вызывается через OpenRouter.
"""

from typing import Literal

import openai
from django.conf import settings
from pydantic import BaseModel, Field, ValidationError

SYSTEM_PROMPT = """Ты аналитик данных. Тебе дают схему PostgreSQL-базы подписочного цифрового сервиса: \
таблицы, колонки, типы, примерное число строк, допустимые значения enum-колонок и частые значения колонок.

Задача: найти таблицу, где каждая строка — оплата клиента, и сопоставить её колонки с единым форматом:
customer_id (кто платил), paid_at (когда оплачено), amount (сколько).

Правила:
- Выбирай таблицу фактических оплат, а не тарифов, логов, выплат партнёрам или возвратов.
- Если сумма хранится в копейках/центах (колонка *_cents, *_kopecks или частые значения вида 49900), \
amount_divisor = 100, иначе 1.
- filters — условия «колонка ∈ значения», все должны выполняться одновременно:
  - если у оплаты есть статус, добавь фильтр ровно по тем значениям, которые означают успешную оплату;
  - пожелание пользователя (например, конкретный проект или продукт) выражай фильтрами. Колонка может быть \
в таблице оплат или в связанной с ней таблице: тогда укажи payments_column (колонка таблицы оплат) \
и ref_column (колонка связанной таблицы, на которую она ссылается);
  - значения бери только из перечисленных в схеме, точно как написано;
  - пробные оплаты не отфильтровывай: их по длительности периода отделяет наш код.
- period — откуда брать длительность оплаченного периода (обычно у тарифа или подписки), тоже можно через связанную таблицу. Если длительности нигде нет, period = null.
- Если подходящей таблицы оплат нет или пожелание пользователя нельзя выразить фильтрами, \
suitable = false и объясни почему.
- reasoning: 2–4 предложения по-русски для финансиста: какая таблица и колонки выбраны и почему, какие фильтры."""


class ColumnRef(BaseModel):
    """Колонка в таблице оплат или в связанной с ней таблице."""

    table_schema: str = Field(description="Схема таблицы, в которой лежит колонка")
    table: str = Field(description="Таблица колонки: таблица оплат или связанная с ней")
    column: str = Field(description="Имя колонки")
    payments_column: str | None = Field(
        description="Для связанной таблицы: колонка таблицы оплат, которая на неё ссылается; иначе null"
    )
    ref_column: str | None = Field(
        description="Для связанной таблицы: колонка связанной таблицы, на которую ссылаются; иначе null"
    )


class Filter(ColumnRef):
    values: list[str] = Field(description="Допустимые значения колонки, точно как в базе")
    reason: str = Field(description="Зачем фильтр, коротко по-русски")


class Period(ColumnRef):
    unit: Literal["iso8601", "days", "months"] = Field(
        description="Формат длительности: iso8601 (P30D, P1M, P1Y), число дней или число месяцев"
    )


class Mapping(BaseModel):
    suitable: bool = Field(description="Найдена ли таблица оплат и выполнимо ли пожелание пользователя")
    table_schema: str = Field(description="Схема таблицы оплат, например public")
    table: str = Field(description="Имя таблицы оплат")
    customer_column: str = Field(description="Колонка с идентификатором клиента")
    date_column: str = Field(description="Колонка с датой/временем оплаты")
    amount_column: str = Field(description="Колонка с суммой оплаты")
    amount_divisor: Literal[1, 100] = Field(description="100, если сумма в копейках/центах, иначе 1")
    filters: list[Filter] = Field(description="Условия отбора оплат")
    period: Period | None = Field(
        description="Где хранится длительность оплаченного периода (тариф, подписка); null, если её нет"
    )
    reasoning: str = Field(description="Пояснение выбора по-русски")


class AgentError(Exception):
    pass


def build_request(schema_text, instructions):
    wish = instructions.strip() or "нет, анализируй все успешные оплаты"
    return f"Пожелание пользователя к анализу: {wish}\n\nСхема базы:\n\n{schema_text}"


def map_schema(schema_text, instructions=""):
    if not settings.OPENROUTER_API_KEY:
        raise AgentError("AI-агент не настроен: не задан OPENROUTER_API_KEY")
    client = openai.OpenAI(base_url="https://openrouter.ai/api/v1", api_key=settings.OPENROUTER_API_KEY)
    try:
        response = client.chat.completions.parse(
            model=settings.AGENT_MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_request(schema_text, instructions)},
            ],
            response_format=Mapping,
            max_tokens=16000,
        )
    except openai.AuthenticationError:
        raise AgentError("AI-агент: неверный OPENROUTER_API_KEY")
    except openai.RateLimitError:
        raise AgentError("AI-агент: превышен лимит запросов, попробуйте позже")
    except openai.APIStatusError as e:
        raise AgentError(f"AI-агент вернул ошибку {e.status_code}")
    except openai.APIConnectionError:
        raise AgentError("AI-агент недоступен (нет соединения)")
    except (ValidationError, openai.LengthFinishReasonError):
        raise AgentError("AI-агент вернул неполный ответ, попробуйте ещё раз")

    choice = response.choices[0]
    if choice.finish_reason != "stop" or choice.message.parsed is None:
        raise AgentError(f"AI-агент не смог разобрать базу (finish_reason={choice.finish_reason})")
    mapping = choice.message.parsed
    if not mapping.suitable:
        raise AgentError(f"Агент не смог выполнить анализ. {mapping.reasoning}")
    return mapping
