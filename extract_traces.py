"""
extract_traces.py

Извлекает данные из PostgreSQL (ata_logs_import) для машинного обучения
(таксономия действий агента) и сохраняет их в traces_for_ml.csv.

Источники (см. docs/table_relationships.txt):
  - v_agent_trace_full    : события (thought = role 'assistant', результаты = role 'tool')
  - v_agent_trace_actions : вызовы инструментов (action, arguments, ...)
  - v_chain_attempts      : список попыток цепочек (ограничение выборки для теста)

Запуск:
    python extract_traces.py
"""

import json

import pandas as pd
from sqlalchemy import create_engine

# Строка подключения к БД
DB_URL = "postgresql://ata_logs:meow2006@127.0.0.1:5432/ata_logs_import"

# Имя выходного файла
OUTPUT_CSV = "traces_for_ml.csv"

# Количество попыток цепочек для тестовой выборки
TEST_LIMIT = 5


def to_text(value):
    """
    Безопасно превращает значение JSONB в текст.

    pd.read_sql через psycopg2 обычно возвращает JSONB уже распарсенным
    (dict/list), но в некоторых окружениях приходит строка JSON.
    Эта функция обрабатывает оба варианта и None/NaN.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, str):
        # Строка может быть как JSON-строкой, так и обычным текстом
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
        # Если это JSON-строка в кавычках, возвращаем саму строку
        if isinstance(parsed, str):
            return parsed
        return json.dumps(parsed, ensure_ascii=False)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def to_dict(value):
    """
    Безопасно превращает значение JSONB в словарь/список Python.

    Если пришла строка JSON - парсим её. Если пришёл уже готовый объект -
    возвращаем как есть. Нераспознанный текст возвращаем без изменений.
    """
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return value
    return value


# Запрос 1: события (assistant = мысли агента, tool = результаты инструментов)
# Ограничение выборки 5 попытками для теста.
EVENTS_QUERY = """
SELECT
    chain_attempt_id,
    step_attempt_id,
    trace_stream_id,
    event_order,
    role,
    tool_name,
    content
FROM v_agent_trace_full
WHERE role IN ('assistant', 'tool')
  AND chain_attempt_id IN (
      SELECT chain_attempt_id
      FROM v_chain_attempts
      LIMIT {limit}
  )
ORDER BY trace_stream_id, event_order
"""

# Запрос 2: действия (вызовы инструментов) для тех же попыток
ACTIONS_QUERY = """
SELECT
    step_attempt_id,
    action,
    arguments,
    action_status,
    action_source,
    tool_call_id
FROM v_agent_trace_actions
WHERE step_attempt_id IN (
      SELECT step_attempt_id
      FROM v_step_attempts
      WHERE chain_attempt_id IN (
          SELECT chain_attempt_id
          FROM v_chain_attempts
          LIMIT {limit}
      )
  )
"""


def main():
    # 1. Подключение к БД
    engine = create_engine(DB_URL)

    # 2. Загрузка двух наборов данных
    events_df = pd.read_sql(EVENTS_QUERY.format(limit=TEST_LIMIT), engine)
    actions_df = pd.read_sql(ACTIONS_QUERY.format(limit=TEST_LIMIT), engine)

    # 3. Приведение JSONB-полей к читаемому виду
    events_df["content"] = events_df["content"].apply(to_text)
    actions_df["arguments"] = actions_df["arguments"].apply(to_text)

    # 4. Объединение.
    # В actions_df нет event_order, поэтому merge по (step_attempt_id, event_order)
    # невозможен. Действия шага агрегируются в одну строку на step_attempt_id,
    # затем присоединяются к событиям (left join, строки событий не теряются).
    # Ограничение: event_order уникален только внутри trace_stream_id, поэтому
    # связь действий с конкретным событием не доказана - это лишь контекст шага.
    actions_agg = (
        actions_df.groupby("step_attempt_id", as_index=False)
        .agg(
            actions=("action", lambda s: " | ".join(s.dropna().astype(str))),
            arguments=("arguments", lambda s: " | ".join(s.dropna().astype(str))),
            action_status=("action_status", lambda s: " | ".join(s.dropna().astype(str))),
            action_source=("action_source", lambda s: " | ".join(s.dropna().astype(str))),
            tool_call_ids=("tool_call_id", lambda s: " | ".join(s.dropna().astype(str))),
        )
    )

    merged_df = events_df.merge(actions_agg, on="step_attempt_id", how="left")

    # Хронологическая сортировка: внутри попытки шага по потоку и event_order
    merged_df = merged_df.sort_values(
        ["step_attempt_id", "trace_stream_id", "event_order"]
    ).reset_index(drop=True)

    # 5. Сохранение результата
    merged_df.to_csv(OUTPUT_CSV, index=False, encoding="utf-8")
    print(f"Сохранено строк: {len(merged_df)} -> {OUTPUT_CSV}")

    # 6. Проверка загрузки
    print("\n=== df.head() ===")
    print(merged_df.head())
    print("\n=== df.info() ===")
    merged_df.info()


if __name__ == "__main__":
    main()
