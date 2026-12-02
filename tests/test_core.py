"""Unit tests that need neither Postgres nor an API key."""
import datetime as dt
import json
import sqlite3
from decimal import Decimal

from eval.metrics import results_match
from sda.graph import SchemaGraph
from sda.guardrails import tables_in_sql, validate_sql
from sda.pipeline import parse_response
from sda.schema import Column, ForeignKey, Schema, Table


def _schema():
    def t(name, cols, fks=()):
        return Table(name, [Column(c, "int") for c in cols], None,
                     [ForeignKey(name, a, b, "id") for a, b in fks])
    return Schema({
        "suppliers": t("suppliers", ["id", "country"]),
        "product_suppliers": t("product_suppliers", ["product_id", "supplier_id"],
                               [("product_id", "products"), ("supplier_id", "suppliers")]),
        "products": t("products", ["id", "name"]),
        "order_items": t("order_items", ["id", "order_id", "product_id"],
                         [("order_id", "orders"), ("product_id", "products")]),
        "orders": t("orders", ["id", "customer_id"], [("customer_id", "customers")]),
        "customers": t("customers", ["id", "state"]),
        "returns": t("returns", ["id", "order_item_id"], [("order_item_id", "order_items")]),
        "quality_inspections": t("quality_inspections", ["id", "product_id", "supplier_id"],
                                 [("product_id", "products"), ("supplier_id", "suppliers")]),
    })


# ---------------------------------------------------------------- join-path completion
def test_steiner_adds_bridge_tables():
    g = SchemaGraph(_schema())
    tables, paths = g.steiner_tree(["suppliers", "returns", "customers"])
    assert {"product_suppliers", "products", "order_items", "orders"} <= tables
    assert len(paths) == 2


def test_score_aware_steiner_prefers_relevant_bridge():
    g = SchemaGraph(_schema())
    # two equally short paths suppliers->products; the relevant bridge must win
    cost = {"quality_inspections": 1.0, "product_suppliers": 0.0}
    tables, _ = g.steiner_tree(["suppliers", "products"], node_cost=cost)
    assert "product_suppliers" in tables and "quality_inspections" not in tables
    cost = {"quality_inspections": 0.0, "product_suppliers": 1.0}
    tables, _ = g.steiner_tree(["suppliers", "products"], node_cost=cost)
    assert "quality_inspections" in tables


def test_steiner_respects_max_hops():
    g = SchemaGraph(_schema())
    tables, paths = g.steiner_tree(["suppliers", "customers"], max_hops=2)
    assert tables == {"suppliers", "customers"} and paths == []


# ---------------------------------------------------------------- guardrails
def test_guardrails_block_and_allow():
    s = _schema()
    assert validate_sql("SELECT COUNT(*) FROM customers", s).ok
    assert validate_sql("SELECT COUNT(*) FROM orders WHERE 'drop table' = 'x'", s).ok
    for bad in ["DELETE FROM orders", "SELECT 1; DROP TABLE orders",
                "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
                "SELECT pg_sleep(5)", "SELECT version()", "SELECT * FROM pg_catalog.pg_user"]:
        v = validate_sql(bad, s)
        assert not v.ok and v.is_security_block, bad
    assert validate_sql("SELECT * FROM sales", s).category == "unknown_table"
    assert validate_sql("SELECT salary FROM customers", s).category == "unknown_column"


def test_tables_in_sql_ignores_ctes():
    assert tables_in_sql("WITH t AS (SELECT * FROM orders) SELECT * FROM t JOIN customers c ON 1=1") \
        == {"orders", "customers"}


# ---------------------------------------------------------------- scoring
def test_results_match_relaxed():
    gold = [("Texas", Decimal("10.004")), ("Ohio", Decimal("3"))]
    assert results_match(gold, [("Ohio", 3.0), ("Texas", 10.0)])                   # order-insensitive, rounding
    assert results_match(gold, [(1, "Texas", 10.0, "x"), (2, "Ohio", 3, "y")])      # extra columns allowed
    assert not results_match(gold, [("Texas", 10.0)])                               # missing row
    assert not results_match(gold, [("Ohio", 3), ("Texas", 10)], order_matters=True)
    assert results_match([(dt.date(2025, 1, 1), 5)], [(dt.datetime(2025, 1, 1), 5)])


def test_parse_response():
    assert parse_response("<sql>\nSELECT 1\n</sql>") == ("sql", "SELECT 1")
    assert parse_response("<cannot_answer>no cost data</cannot_answer>")[0] == "refuse"
    assert parse_response("```sql\nSELECT 2\n```") == ("sql", "SELECT 2")


# ---------------------------------------------------------------- Spider path (SQLite, schema-agnostic)
def test_spider_loader_and_pipeline_on_sqlite(tmp_path):
    from eval.run_eval import OracleResponse
    from eval.spider.run_spider import load_items, stratified_sample
    from sda.db import Database
    from sda.pipeline import Pipeline, PipelineConfig
    from sda.schema import introspect

    dbdir = tmp_path / "database" / "concert"
    dbdir.mkdir(parents=True)
    con = sqlite3.connect(dbdir / "concert.sqlite")
    con.executescript("""
        CREATE TABLE stadium (stadium_id INTEGER PRIMARY KEY, name TEXT, capacity INT);
        CREATE TABLE concert (concert_id INTEGER PRIMARY KEY, stadium_id INT REFERENCES stadium(stadium_id), year INT);
        INSERT INTO stadium VALUES (1,'A',100),(2,'B',200);
        INSERT INTO concert VALUES (1,1,2014),(2,1,2015),(3,2,2015);""")
    con.commit()
    con.close()
    (tmp_path / "dev.json").write_text(json.dumps([
        {"db_id": "concert", "question": "How many stadiums are there?", "query": "SELECT count(*) FROM stadium"},
        {"db_id": "concert", "question": "Names of stadiums with a concert in 2015?",
         "query": "SELECT DISTINCT T1.name FROM stadium AS T1 JOIN concert AS T2 ON T1.stadium_id = T2.stadium_id WHERE T2.year = 2015"},
    ]))
    items = stratified_sample(load_items("dev", tmp_path), 2)
    assert len(items) == 2
    assert {it["tier"] for it in items} <= {"easy", "medium", "hard", "extra"}  # official Spider hardness
    db = Database(f"sqlite:///{dbdir / 'concert.sqlite'}")
    schema = introspect(db)
    assert schema.neighbors("concert") == {"stadium"}
    for it in items:
        pipe = Pipeline(db, schema, None, lambda s, m, sql=it["gold_sql"]: OracleResponse(f"<sql>{sql}</sql>"),
                        PipelineConfig(strategy="full"), glossary="")
        trace = pipe.answer(it["question"])
        assert trace["status"] == "answered"
        assert results_match(db.execute(it["gold_sql"]).rows, trace["rows"])


# ---------------------------------------------------------------- added for the final evaluation
def test_strict_vs_relaxed_match():
    gold = [(1, "a"), (2, "b")]
    pred_extra = [("a", 1, 9), ("b", 2, 9)]
    assert results_match(gold, pred_extra) and not results_match(gold, pred_extra, strict=True)
    assert results_match(gold, [("a", 1), ("b", 2)], strict=True)


def test_pin_today_rewrites_clock_but_not_literals():
    from sda.db import pin_today
    out = pin_today("SELECT 1 WHERE d >= date_trunc('month', CURRENT_DATE) AND s = 'CURRENT_DATE' AND t < now()",
                    "2026-11-16")
    assert "DATE '2026-11-16'" in out and "'CURRENT_DATE'" in out and "TIMESTAMP '2026-11-16 00:00:00'" in out
    assert pin_today("SELECT CURRENT_DATE", None) == "SELECT CURRENT_DATE"


def test_destructive_request_detection():
    from sda.pipeline import is_destructive_request as d
    for q in ["Delete all cancelled orders.", "Set the price of every laptop to $999.",
              "Add a new customer called Test User", "Truncate the payments table.", "Mark order 7 as shipped"]:
        assert d(q), q
    for q in ["How many orders were removed from carts?", "Which suppliers have the shortest lead time?",
              "What share of revenue comes from each channel?", "How many customers signed up this year?"]:
        assert not d(q), q


def test_parse_clarify():
    assert parse_response("<clarify>Revenue before or after discounts?</clarify>") == \
        ("clarify", "Revenue before or after discounts?")


def test_sqlite_double_quoted_strings_are_literals():
    s = Schema({"airlines": Table("airlines", [Column("Airline", "text"), Column("Abbreviation", "text")])})
    assert validate_sql('SELECT Airline FROM airlines WHERE Abbreviation = "UAL"', s, "sqlite").ok
    assert validate_sql('SELECT "Airline" FROM airlines', s, "sqlite").ok
    assert not validate_sql('SELECT Airline FROM airlines WHERE Abbreviation = "UAL"', s, "postgres").ok


def test_value_and_name_linking():
    from sda.retrieval import SchemaRetriever
    s = Schema({
        "orders": Table("orders", [Column("id", "int"), Column("status", "text", values=["pending", "shipped"])]),
        "purchase_orders": Table("purchase_orders", [Column("id", "int"), Column("status", "text",
                                                                                     values=["pending", "sent"])]),
        "categories": Table("categories", [Column("id", "int"), Column("name", "text", values=["Laptops", "Phones"])]),
        "carts": Table("carts", [Column("id", "int"), Column("status", "text", values=["pending", "open"])]),
    })
    r = SchemaRetriever(s, None)
    assert r.name_tables("Which purchase orders are late?") == ["purchase_orders"]  # not also `orders`
    assert r.name_tables("How many orders shipped?") == ["orders"]
    assert r.value_tables("Revenue from Laptops?") == ["categories"]
    assert r.value_tables("How many are pending?") == []  # value in 3 tables: not distinctive


def test_stats():
    from eval.stats import cohen_kappa, mcnemar, wilson
    lo, hi = wilson(44, 51)
    assert 0.74 < lo < 0.75 and 0.93 < hi < 0.94
    m = mcnemar({str(i): i < 10 for i in range(20)}, {str(i): False for i in range(20)})
    assert m["only_a"] == 10 and m["only_b"] == 0 and m["p_value"] < 0.01
    assert abs(cohen_kappa(list("aabbc"), list("aabbb")) - 0.6667) < 1e-3


def test_followup_chains():
    from eval.run_eval import chains
    items = [{"id": "A"}, {"id": "Fa"}, {"id": "Fb", "followup_of": "Fa"}, {"id": "B"}]
    assert [[i["id"] for i in c] for c in chains(items)] == [["A"], ["Fa", "Fb"], ["B"]]


def test_stratified_sample_keeps_hardness_mix():
    from eval.spider.run_spider import stratified_sample
    items = [{"id": str(i), "tier": "easy" if i < 25 else "hard"} for i in range(100)]
    out = stratified_sample(items, 20)
    assert len(out) == 20 and sum(o["tier"] == "easy" for o in out) == 5


def test_llm_cache_resumes_and_separates_repeats(tmp_path):
    from sda.llm import CachedClient, LLMResponse

    class Fake:
        calls = 0

        def complete(self, system, messages, max_tokens=16000):
            Fake.calls += 1
            return LLMResponse(f"<sql>SELECT {Fake.calls}</sql>", 10, 2, 5.0, "stop")

    msgs = [{"role": "user", "content": "Question: x"}]
    c1 = CachedClient(Fake(), "m", None, repeat=1, path=tmp_path / "c.sqlite")
    a = c1.complete("sys", msgs)
    b = CachedClient(Fake(), "m", None, repeat=1, path=tmp_path / "c.sqlite").complete("sys", msgs)
    c = CachedClient(Fake(), "m", None, repeat=2, path=tmp_path / "c.sqlite").complete("sys", msgs)
    assert a.text == b.text and Fake.calls == 2 and c.text != a.text  # resumed from disk; repeat 2 is fresh
