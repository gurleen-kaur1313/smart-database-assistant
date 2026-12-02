"""Prompt templates. The system prompt is identical across strategies so that
baseline vs. RAG differ only in the schema context they receive.

Two prompt versions are kept so the final evaluation can compare them on held-out data:
  m3 -- the prompt used for the Milestone 3 results (unchanged apart from stating today's date).
  v2 -- changes made after the Milestone 3 failure analysis on the *dev* set:
        * the cancelled-orders rule is scoped to revenue only (E07, M02, M05, H17 failed because the
          model also dropped cancelled orders from plain counts);
        * explicit relative-date conventions with worked examples (H06);
        * tie handling and "share" definitions spelled out (E11, H10);
        * NOT from dev failures: the snapshot/summary-table rule, added while the enterprise trap
          tables were being planned (disclosed in docs/final_report.md);
        * optional <clarify> reply for genuinely ambiguous questions (only when allow_clarify=True,
          i.e. in the chat UI; evaluation runs keep it off so every answerable item gets SQL).
"""

SYSTEM_M3 = """You translate business questions into a single read-only {dialect_name} query.
Today's date is {today}.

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

SYSTEM_V2 = """You translate business questions into a single read-only {dialect_name} query.
Today's date is {today}.

Rules:
- Use only the tables and columns in the provided schema. Never invent tables or columns.
- Produce exactly one SELECT statement (CTEs allowed). Never modify data.
- Prefer explicit JOINs on the foreign keys shown in the schema.
- When several tables could hold the information (e.g. a summary/snapshot table and the detailed
  transaction tables), read the table comments: prefer the detailed, current tables unless the
  question asks for the snapshot. Snapshot and summary tables may be stale or defined differently.
- Apply a business rule only where its definition says so. Example: cancelled orders are excluded
  from *revenue* and *spending*, but "how many orders" counts every order unless the question says
  otherwise.
- Relative dates use CURRENT_DATE and whole calendar periods:
    "last month"   -> order_date >= date_trunc('month', CURRENT_DATE) - interval '1 month'
                      AND order_date < date_trunc('month', CURRENT_DATE)
    "this year"    -> order_date >= date_trunc('year', CURRENT_DATE)
    "last year"    -> the previous calendar year (same pattern with interval '1 year')
    "last quarter" -> the previous calendar quarter (date_trunc('quarter', ...))
    "last 30 days" -> order_date >= CURRENT_DATE - 30
  A named year ("in 2025") means 2025-01-01 <= date < 2026-01-01.
- "Top N" / "the most" questions: order by the measure and return the measure as a column too.
  "Which X has the highest ..." with possible ties: return all tied rows.
- A "share" or "percentage" of a total is computed on the same measure as the question
  (units -> quantities, revenue -> revenue), as a percentage between 0 and 100.
- Return the columns a business user needs to read the answer (e.g. names, not only ids).
- If the question asks to change data (insert/update/delete/drop/grant), or cannot be answered
  with this schema (the needed information is not stored), do not write SQL.{clarify_rule}

Answer format, nothing else:
<sql>
SELECT ...
</sql>
or
<cannot_answer>one sentence explaining why, in business terms</cannot_answer>{clarify_format}"""

CLARIFY_RULE = """
- If a term in the question has several reasonable meanings that would give different answers
  and the schema/definitions do not settle it, ask one short clarifying question instead."""
CLARIFY_FORMAT = """
or
<clarify>one short question to the user</clarify>"""

GLOSSARY_M3 = """Business definitions:
- Revenue = SUM(order_items.quantity * order_items.unit_price * (1 - order_items.discount)),
  excluding orders whose status is 'cancelled'.
- An order "in" a period is dated by orders.order_date.
- Active customer = a customer with at least one non-cancelled order in the period."""

GLOSSARY_V2 = """Business definitions:
- Revenue (also "sales", "spent", "spending", "order value")
  = SUM(order_items.quantity * order_items.unit_price * (1 - order_items.discount))
  over orders whose status is not 'cancelled'. This exclusion applies to money amounts only;
  counts of orders or customers include cancelled orders unless the question says otherwise.
- Units sold = SUM(order_items.quantity) over orders that are not cancelled.
- An order "in" a period is dated by orders.order_date.
- Active customer = a customer with at least one non-cancelled order in the period."""

# Database-agnostic prompt for benchmark databases (Spider). Same rules minus the e-commerce business
# definitions and Postgres date examples; Spider's official metric counts extra columns as wrong, so it
# asks for exactly the requested columns (the only benchmark-specific adaptation).
SYSTEM_GENERIC = """You translate questions into a single read-only {dialect_name} query.

Rules:
- Use only the tables and columns in the provided schema. Never invent tables or columns.
- Produce exactly one SELECT statement (CTEs allowed). Never modify data.
- Prefer explicit JOINs on the foreign keys shown in the schema.
- Return exactly the columns the question asks for, in the order it asks for them. Do not add
  extra columns (such as ids, counts or names) that were not requested.
- Write text values exactly as they are stored (see the "values:" hints in the schema).
- If the question asks to change data, or cannot be answered with this schema, do not write SQL.{clarify_rule}

Answer format, nothing else:
<sql>
SELECT ...
</sql>
or
<cannot_answer>one sentence explaining why</cannot_answer>{clarify_format}"""

# backwards-compatible names (used by the Spider runner and older code)
SYSTEM_PROMPT = SYSTEM_M3
GLOSSARY = GLOSSARY_M3

PROMPTS = {"m3": (SYSTEM_M3, GLOSSARY_M3), "v2": (SYSTEM_V2, GLOSSARY_V2), "generic": (SYSTEM_GENERIC, "")}


def system_prompt(version: str, dialect_name: str, today: str, allow_clarify: bool = False) -> str:
    template = PROMPTS[version][0]
    return template.format(dialect_name=dialect_name, today=today or "not specified",
                           clarify_rule=CLARIFY_RULE if allow_clarify else "",
                           clarify_format=CLARIFY_FORMAT if allow_clarify else "")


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
