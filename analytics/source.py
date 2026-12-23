"""Подключение к базе пользователя: только чтение, только внешние адреса."""

import ipaddress
import math
import re
import socket
from contextlib import contextmanager
from decimal import Decimal
from urllib.parse import unquote, urlsplit

import psycopg
from django.conf import settings
from psycopg import sql

MAX_ROWS = 1_000_000
DEFAULT_PERIOD_DAYS = 30  # если длительности периода в базе нет, оплата считается месячной
MIN_VALUE_SHARE = 0.01  # агенту показываем только значения, которые есть хотя бы в 1% строк
MAX_VALUES = 30
MAX_DISTINCT = 100  # колонка категориальная, если в ней не больше 100 разных значений
HIDDEN_TYPES = ("uuid", "json", "jsonb", "bytea", "date", "timestamp")  # значения бесполезны агенту и могут быть ID
MAX_TABLES = 100


class SourceError(Exception):
    pass


def parse_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme not in ("postgres", "postgresql"):
        raise SourceError("Нужна ссылка вида postgresql://user:password@host:5432/dbname")
    try:
        port = parts.port or 5432
    except ValueError:
        raise SourceError("Некорректный порт в ссылке")
    dbname = parts.path.lstrip("/")
    if not parts.hostname or not dbname:
        raise SourceError("В ссылке не хватает хоста или имени базы")
    return {
        "host": parts.hostname,
        "port": port,
        "dbname": unquote(dbname),
        "user": unquote(parts.username or ""),
        "password": unquote(parts.password or ""),
    }


def display_name(params):
    return f"{params['host']}:{params['port']}/{params['dbname']}"


def resolve_host(host, port):
    """Возвращает IP для подключения. Внутренние адреса запрещены (защита от SSRF)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise SourceError(f"Не удалось найти хост {host}")
    addresses = {info[4][0] for info in infos}
    if host not in settings.SOURCE_DB_ALLOWED_HOSTS and not all(
        ipaddress.ip_address(a).is_global for a in addresses
    ):
        raise SourceError("Подключение к адресам внутренней сети запрещено")
    return sorted(addresses)[0]


@contextmanager
def connect(params):
    # Подключаемся к уже проверенному IP (hostaddr), чтобы DNS не подменил адрес после проверки.
    hostaddr = resolve_host(params["host"], params["port"])
    try:
        conn = psycopg.connect(**params, hostaddr=hostaddr, connect_timeout=10)
    except psycopg.Error as e:
        raise SourceError(f"Не удалось подключиться к базе: {e}")
    try:
        conn.read_only = True
        conn.execute("SET statement_timeout = '60s'")
        yield conn
    except psycopg.Error as e:
        raise SourceError(f"Ошибка при чтении базы: {e}")
    finally:
        conn.close()


def describe(conn):
    """Схема базы: {(schema, table): {column: type}}."""
    rows = conn.execute(
        """
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
          AND table_schema NOT LIKE 'pg_toast%'
        ORDER BY table_schema, table_name, ordinal_position
        """
    ).fetchall()
    schema = {}
    for table_schema, table, column, data_type in rows:
        schema.setdefault((table_schema, table), {})[column] = data_type
    if not schema:
        raise SourceError("В базе нет доступных таблиц (проверьте права пользователя)")
    if len(schema) > MAX_TABLES:
        raise SourceError(f"Слишком много таблиц ({len(schema)}), максимум {MAX_TABLES}")
    return schema


def describe_for_agent(conn, schema):
    """Текст для агента без строк данных: колонки, типы, размер таблиц, значения enum-ов
    и частые значения категориальных колонок из статистики Postgres (pg_stats).

    Значение колонки попадает к агенту, только если колонка категориальная (≤ MAX_DISTINCT разных
    значений), не uuid/json/дата, а само значение встречается минимум в 1% строк. Так статусы,
    тарифы и проекты агент видит, а email, хеши, токены и ID пользователей — нет."""
    rows_estimate = dict(
        ((s, t), n)
        for s, t, n in conn.execute(
            "SELECT n.nspname, c.relname, c.reltuples::bigint FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace"
        )
    )
    enum_values = {
        (s, t, c): labels
        for s, t, c, labels in conn.execute(
            """
            SELECT col.table_schema, col.table_name, col.column_name, array_agg(e.enumlabel ORDER BY e.enumsortorder)
            FROM information_schema.columns col
            JOIN pg_namespace tn ON tn.nspname = col.udt_schema
            JOIN pg_type t ON t.typname = col.udt_name AND t.typnamespace = tn.oid
            JOIN pg_enum e ON e.enumtypid = t.oid
            GROUP BY 1, 2, 3
            """
        )
    }
    common_values = {}
    for s, t, c, values, freqs, n_distinct in conn.execute(
        "SELECT schemaname, tablename, attname, most_common_vals::text::text[], most_common_freqs, n_distinct "
        "FROM pg_stats WHERE most_common_vals IS NOT NULL"
    ):
        distinct = n_distinct if n_distinct > 0 else -n_distinct * max(rows_estimate.get((s, t), 0), 0)
        data_type = schema.get((s, t), {}).get(c, "")
        if distinct > MAX_DISTINCT or data_type.startswith(HIDDEN_TYPES):
            continue
        frequent = [str(v)[:40] for v, f in zip(values, freqs) if f >= MIN_VALUE_SHARE][:MAX_VALUES]
        if frequent:
            common_values[(s, t, c)] = frequent

    parts = []
    for (table_schema, table), columns in schema.items():
        lines = []
        for name, data_type in columns.items():
            key = (table_schema, table, name)
            line = f"  {name} {data_type}"
            if key in enum_values:
                line += f"; значения: {', '.join(enum_values[key])}"
            elif key in common_values:
                line += f"; частые значения: {', '.join(common_values[key])}"
            lines.append(line)
        size = rows_estimate.get((table_schema, table), -1)
        header = f"Таблица {table_schema}.{table}" + (f" (~{size} строк)" if size >= 0 else "")
        parts.append(header + "\n" + "\n".join(lines))
    return "\n\n".join(parts)


def check_columns(schema, table_schema, table, columns):
    known = schema.get((table_schema, table))
    if known is None:
        raise SourceError(f"Агент указал несуществующую таблицу {table_schema}.{table}")
    missing = [c for c in columns if c not in known]
    if missing:
        raise SourceError(f"Агент указал несуществующие колонки {table_schema}.{table}: {', '.join(missing)}")


def check_ref(schema, mapping, ref):
    """Колонка ref должна быть в таблице оплат или в связанной таблице с указанной связью."""
    check_columns(schema, ref.table_schema, ref.table, [ref.column])
    if is_payments_table(mapping, ref):
        return
    if not (ref.payments_column and ref.ref_column):
        raise SourceError(f"Для {ref.table}.{ref.column} агент не указал связь с таблицей оплат")
    check_columns(schema, ref.table_schema, ref.table, [ref.ref_column])
    check_columns(schema, mapping.table_schema, mapping.table, [ref.payments_column])


def is_payments_table(mapping, ref):
    return (ref.table_schema, ref.table) == (mapping.table_schema, mapping.table)


def filter_condition(mapping, f):
    """Условие «колонка ∈ значения»: в самой таблице оплат или через связанную таблицу."""
    if not f.values:
        raise SourceError(f"Агент указал фильтр по {f.column} без значений")
    column = sql.Identifier(f.column)
    if is_payments_table(mapping, f):
        return sql.SQL("{}::text = ANY(%s)").format(column)
    return sql.SQL("{} IN (SELECT {} FROM {}.{} WHERE {}::text = ANY(%s))").format(
        sql.Identifier(f.payments_column),
        sql.Identifier(f.ref_column),
        sql.Identifier(f.table_schema),
        sql.Identifier(f.table),
        column,
    )


def period_expression(mapping):
    """Длительность оплаченного периода как текст: колонка таблицы оплат или связанной таблицы."""
    p = mapping.period
    if p is None:
        return sql.SQL("NULL")
    if is_payments_table(mapping, p):
        return sql.SQL("{}::text").format(sql.Identifier(p.column))
    return sql.SQL("(SELECT {}::text FROM {}.{} AS ref WHERE ref.{} = {}.{}.{})").format(
        sql.Identifier(p.column),
        sql.Identifier(p.table_schema),
        sql.Identifier(p.table),
        sql.Identifier(p.ref_column),
        sql.Identifier(mapping.table_schema),
        sql.Identifier(mapping.table),
        sql.Identifier(p.payments_column),
    )


ISO_DURATION = re.compile(r"^P(?:(\d+)Y)?(?:(\d+)M)?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def period_days(value, unit):
    """Длительность в целых днях: P30D → 30, P1M → 30, P1Y → 365, PT1H → 1 (неполный день округляем вверх).
    Без длительности оплата считается месячной."""
    if value is None:
        return DEFAULT_PERIOD_DAYS
    text = value.strip().upper()
    if unit == "iso8601":
        match = ISO_DURATION.match(text)
        if not match or text in ("P", "PT") or text.endswith("T"):
            raise SourceError(f"Непонятная длительность периода: {value!r}")
        years, months, weeks, days, hours, minutes, seconds = (int(g or 0) for g in match.groups())
        return years * 365 + months * 30 + weeks * 7 + days + math.ceil((hours * 3600 + minutes * 60 + seconds) / 86400)
    if not text.isdigit():
        raise SourceError(f"Непонятная длительность периода: {value!r}")
    return int(text) * (30 if unit == "months" else 1)


def extract_payments(conn, schema, mapping, until):
    """Успешные оплаты в едином формате (customer_id, paid_at, amount, period_days) с датой < until."""
    check_columns(schema, mapping.table_schema, mapping.table,
                  [mapping.customer_column, mapping.date_column, mapping.amount_column])
    for ref in [*mapping.filters, *([mapping.period] if mapping.period else [])]:
        check_ref(schema, mapping, ref)

    customer, date, amount = (
        sql.Identifier(c) for c in (mapping.customer_column, mapping.date_column, mapping.amount_column)
    )
    conditions = [sql.SQL("{} < %s").format(date), sql.SQL("{} > 0").format(amount), sql.SQL("{} IS NOT NULL").format(customer)]
    params = [mapping.amount_divisor, until]
    for f in mapping.filters:
        conditions.append(filter_condition(mapping, f))
        params.append(f.values)
    query = sql.SQL("SELECT {}::text, ({})::date, ({})::numeric / %s, {} FROM {}.{} WHERE {} LIMIT %s").format(
        customer, date, amount, period_expression(mapping),
        sql.Identifier(mapping.table_schema), sql.Identifier(mapping.table),
        sql.SQL(" AND ").join(conditions),
    )
    params.append(MAX_ROWS + 1)

    rows = conn.execute(query, params).fetchall()
    if len(rows) > MAX_ROWS:
        raise SourceError(f"Слишком много платежей (больше {MAX_ROWS:,}), сузьте выборку")
    cent = Decimal("0.01")
    unit = mapping.period.unit if mapping.period else None
    return [
        (customer_id, paid_at, value.quantize(cent), period_days(period, unit))
        for customer_id, paid_at, value, period in rows
    ]
