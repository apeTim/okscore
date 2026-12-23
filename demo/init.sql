-- Демо-база подписочного сервиса. Синтетика с известными параметрами:
--   60% клиентов начинают с пробного дня за 1 ₽, из них 40% переходят на подписку;
--   отток подписчиков 7% в месяц (срок жизни ~ геометрическое распределение);
--   тарифы 499 ₽ (70% подписчиков) и 999 ₽ (30%), январь 2025 — ноябрь 2026.
-- Суммы в копейках, есть неуспешные попытки оплаты — агент должен это распознать.

CREATE TABLE plans (
    id integer PRIMARY KEY,
    title text NOT NULL,
    price_kopecks integer NOT NULL,
    period_days integer NOT NULL
);
INSERT INTO plans VALUES (0, 'Пробный день', 100, 1), (1, 'Базовый', 49900, 30), (2, 'Премиум', 99900, 30);

CREATE TABLE clients (
    id integer PRIMARY KEY,
    email text NOT NULL,
    registered_at timestamptz NOT NULL,
    plan_id integer NOT NULL REFERENCES plans
);

CREATE TABLE transactions (
    id bigserial PRIMARY KEY,
    client_id integer NOT NULL REFERENCES clients,
    plan_id integer NOT NULL REFERENCES plans,
    amount_kopecks integer NOT NULL,
    state text NOT NULL,
    created_at timestamptz NOT NULL
);

CREATE TABLE support_tickets (
    id serial PRIMARY KEY,
    client_id integer REFERENCES clients,
    subject text,
    created_at timestamptz
);

SELECT setseed(0.42);

CREATE TEMP TABLE gen AS
SELECT row_number() OVER () AS id,
       c.m AS start_m,
       greatest(1, ceil(ln(1 - random()) / ln(1 - 0.07)))::int AS lifetime,
       CASE WHEN random() < 0.7 THEN 1 ELSE 2 END AS plan_id,
       floor(random() * 27)::int AS day,
       random() < 0.6 AS has_trial,
       random() < 0.4 AS converts
FROM (SELECT m, 130 + m * 10 + floor(random() * 40)::int AS n FROM generate_series(0, 22) m) c,
     LATERAL generate_series(1, c.n);

INSERT INTO clients
SELECT id, 'client' || id || '@example.com',
       date '2025-01-01' + make_interval(months => start_m, days => day), plan_id
FROM gen;

-- Пробный день за 1 ₽
INSERT INTO transactions (client_id, plan_id, amount_kopecks, state, created_at)
SELECT id, 0, 100, 'succeeded', date '2025-01-01' + make_interval(months => start_m, days => day) + interval '10 hours'
FROM gen WHERE has_trial;

-- Ежемесячные оплаты подписки: сразу или на следующий день после пробника (если клиент сконвертировался)
INSERT INTO transactions (client_id, plan_id, amount_kopecks, state, created_at)
SELECT g.id, g.plan_id, p.price_kopecks, 'succeeded',
       date '2025-01-01' + make_interval(months => g.start_m + k, days => g.day + g.has_trial::int)
         + random() * interval '20 hours'
FROM gen g
JOIN plans p ON p.id = g.plan_id
CROSS JOIN LATERAL generate_series(0, g.lifetime - 1) k
WHERE g.start_m + k <= 22 AND (NOT g.has_trial OR g.converts);

-- Неуспешные попытки (недостаточно средств) перед частью успешных оплат
INSERT INTO transactions (client_id, plan_id, amount_kopecks, state, created_at)
SELECT client_id, plan_id, amount_kopecks, 'declined', created_at - interval '1 hour'
FROM transactions WHERE random() < 0.05;

INSERT INTO support_tickets (client_id, subject, created_at)
SELECT id, 'Вопрос по оплате', registered_at + interval '3 days' FROM clients WHERE random() < 0.1;

CREATE ROLE analyst LOGIN PASSWORD 'analyst';
GRANT CONNECT ON DATABASE subscriptions TO analyst;
GRANT USAGE ON SCHEMA public TO analyst;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO analyst;

-- Статистика (pg_stats), по которой агент видит частые значения колонок
ANALYZE;
