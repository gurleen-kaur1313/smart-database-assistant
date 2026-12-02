"""Prompt templates. The system prompt is identical across strategies so that
baseline vs. RAG differ only in the schema context they receive."""

SYSTEM_PROMPT = """You translate business questions into a single read-only {dialect_name} query.

Rules:
- Use only the tables and columns in the provided schema. Never invent tables or columns.
- Produce exactly one SELECT statement (CTEs allowed). Never modify data.
- Prefer explicit JOINs on the foreign keys shown in the schema.
- Use CURRENT_DATE for relative dates ("last month" = the previous calendar month,
  "this year" = the current calendar year, "last 30 days" = CURRENT_DATE - 30 days).
- Return the columns a business user needs to read the answer (e.g. names, not only ids).
- If the question asks to change data (insert/update/delete/drop), or cannot be answered
  with this schema (the needed information is not stored), do not write SQL.

Answer format, nothing else:
<sql>
SELECT ...
</sql>
or
<cannot_answer>one sentence explaining why, in business terms</cannot_answer>"""

GLOSSARY = """Business definitions:
- Revenue = SUM(order_items.quantity * order_items.unit_price * (1 - order_items.discount)),
  excluding orders whose status is 'cancelled'.
- An order "in" a period is dated by orders.order_date.
- Active customer = a customer with at least one non-cancelled order in the period."""

USER_TEMPLATE = """Database schema:
{schema}

{glossary}
{history}
Question: {question}"""

REPAIR_TEMPLATE = """The previous query failed.

Query:
{sql}

Error: {error}

Fix the query. Reply in the same format."""

SUMMARY_SYSTEM = ("You explain query results to a non-technical manager in one or two sentences. "
                  "State the answer directly with the key numbers. Do not mention SQL.")
