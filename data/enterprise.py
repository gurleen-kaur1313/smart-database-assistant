"""A *real* 235-table enterprise database (answer to Milestone 3 feedback).

The Milestone 3 scaling experiment padded the prompt with 220 distractor tables that existed only
as schema text: they had no rows, mostly came from templates, and were chosen *not* to overlap with
the business concepts in the questions. A real enterprise database is harder because extra tables
hold data, join to the core tables, and *overlap* with core concepts: a reporting roll-up that also
says "sales", a stale snapshot of the catalogue, a second address table with a different state.

This script builds `sda_enterprise` (a copy of the 15-table e-commerce database) and adds 220 more
physical, populated tables with real foreign keys:

* 65 hand-written department tables (support, loyalty, marketing, procurement, HR, ...),
  the former "hard negatives", now with data and usable by questions;
* 11 OVERLAP tables that look like the core tables but differ in definition or freshness
  (see OVERLAP below; each comment states the difference, as a data catalogue would);
* 144 generic department tables (legal, facilities, ...) with data.

The enterprise gold set (eval/gold/gold_enterprise.py) asks questions that need the extra tables
and questions where an overlap table is a plausible but wrong source.
Gold queries for the original 15 tables still hold here: core data is unchanged.

    python -m data.enterprise            # (re)creates sda_enterprise next to sda_ecommerce
"""
from __future__ import annotations

import datetime as dt
import random
import re
from collections import defaultdict

import psycopg2

from data.distractors import DEPARTMENTS, ENTITIES, HARD_NEGATIVES
from sda.config import settings

TOTAL_TABLES = 235
SEED = 11
START, END = dt.date(2024, 1, 1), dt.date(2026, 11, 15)
TODAY = dt.date.fromisoformat(settings.today or "2026-11-16")

US_STATES = ["California", "Texas", "New York", "Florida", "Illinois", "Washington", "Ohio", "Georgia",
             "Pennsylvania", "Arizona", "Colorado", "Massachusetts", "Oregon", "Michigan", "North Carolina"]
CITIES = ["Austin", "Seattle", "Denver", "Chicago", "Boston", "Miami", "Phoenix", "Atlanta", "Portland",
          "Columbus", "Dallas", "San Diego", "Detroit", "Charlotte", "Albany"]

# --------------------------------------------------------------------------------------------
# Overlap tables: same vocabulary as core tables, different meaning. Built with INSERT ... SELECT
# from the core data so they are consistent *except* for the documented difference.
OVERLAP = [
    ("daily_sales_summary",
     "Nightly reporting snapshot of GROSS sales per day and channel: list value before discounts and "
     "INCLUDING cancelled orders. For dashboards; not net revenue.",
     """summary_date date NOT NULL, channel text NOT NULL, gross_sales numeric(12,2) NOT NULL,
        order_count int NOT NULL, PRIMARY KEY (summary_date, channel)""",
     """INSERT INTO daily_sales_summary
        SELECT o.order_date, o.channel, SUM(oi.quantity * oi.unit_price), COUNT(DISTINCT o.order_id)
        FROM orders o JOIN order_items oi ON oi.order_id = o.order_id GROUP BY 1, 2"""),
    ("monthly_category_sales",
     "Monthly roll-up of units and gross sales (before discounts, all order statuses) per product "
     "category for the BI dashboard. Refreshed manually; last refresh covers months up to August 2026.",
     """month date NOT NULL, category_id int NOT NULL REFERENCES categories(category_id),
        units_sold int NOT NULL, gross_sales numeric(12,2) NOT NULL, PRIMARY KEY (month, category_id)""",
     """INSERT INTO monthly_category_sales
        SELECT date_trunc('month', o.order_date)::date, p.category_id, SUM(oi.quantity),
               SUM(oi.quantity * oi.unit_price)
        FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
        JOIN products p ON p.product_id = oi.product_id
        WHERE o.order_date < DATE '2026-09-01' GROUP BY 1, 2"""),
    ("customer_addresses",
     "Billing and shipping addresses of customers. The billing address is the registered address "
     "(same state as customers.state); a customer's default shipping address can be in another state.",
     """address_id serial PRIMARY KEY, customer_id int NOT NULL REFERENCES customers(customer_id),
        address_type text NOT NULL, street text NOT NULL, city text NOT NULL, state text NOT NULL,
        zip text NOT NULL, is_default boolean NOT NULL""",
     None),  # python-generated (random shipping states)
    ("invoices",
     "Invoices issued to business customers (Corporate and Small Business segments) for their "
     "non-cancelled orders. amount_due is the order's net value.",
     """invoice_id serial PRIMARY KEY, order_id int NOT NULL REFERENCES orders(order_id),
        invoice_date date NOT NULL, due_date date NOT NULL, amount_due numeric(12,2) NOT NULL,
        amount_paid numeric(12,2) NOT NULL, status text NOT NULL""",
     None),
    ("sales_team",
     "Sales representatives' team assignment and 2026 revenue quota (one row per sales employee).",
     """employee_id int PRIMARY KEY REFERENCES employees(employee_id), rep_code text NOT NULL,
        team text NOT NULL, quota_2026 numeric(12,2) NOT NULL""",
     None),
    ("product_catalog_snapshot",
     "Frozen copy of the product catalogue taken on 2025-01-01 for the annual audit. Prices and "
     "active flags are as of that date; the live catalogue is the products table.",
     """snapshot_id serial PRIMARY KEY, product_id int NOT NULL REFERENCES products(product_id),
        name text NOT NULL, list_price numeric(10,2) NOT NULL, is_active boolean NOT NULL,
        snapshot_date date NOT NULL""",
     None),
    ("customer_lifetime_value",
     "Quarterly CRM extract of each customer's net spending and order count. Last computed on "
     "2026-06-30; not updated since.",
     """customer_id int PRIMARY KEY REFERENCES customers(customer_id), total_spent numeric(12,2) NOT NULL,
        order_count int NOT NULL, last_order_date date, computed_on date NOT NULL""",
     """INSERT INTO customer_lifetime_value
        SELECT c.customer_id,
               COALESCE(SUM(oi.quantity * oi.unit_price * (1 - oi.discount))
                        FILTER (WHERE o.status <> 'cancelled'), 0),
               COUNT(DISTINCT o.order_id), MAX(o.order_date), DATE '2026-06-30'
        FROM customers c
        LEFT JOIN orders o ON o.customer_id = c.customer_id AND o.order_date <= DATE '2026-06-30'
        LEFT JOIN order_items oi ON oi.order_id = o.order_id
        GROUP BY c.customer_id"""),
    ("product_review_summary",
     "Cached review statistics per product shown on product pages; recomputed on 2026-03-31.",
     """product_id int PRIMARY KEY REFERENCES products(product_id), avg_rating numeric(3,2) NOT NULL,
        review_count int NOT NULL, as_of date NOT NULL""",
     """INSERT INTO product_review_summary
        SELECT product_id, ROUND(AVG(rating), 2), COUNT(*), DATE '2026-03-31'
        FROM reviews WHERE created_at <= DATE '2026-03-31' GROUP BY product_id"""),
    ("employee_directory",
     "Contact details of employees (work email, desk phone, office city).",
     """employee_id int PRIMARY KEY REFERENCES employees(employee_id), work_email text NOT NULL,
        desk_phone text NOT NULL, office_city text NOT NULL""",
     None),
    ("supplier_scorecards",
     "Quarterly supplier delivery scorecards: share of on-time deliveries and defect rate.",
     """scorecard_id serial PRIMARY KEY, supplier_id int NOT NULL REFERENCES suppliers(supplier_id),
        quarter text NOT NULL, on_time_pct numeric(5,2) NOT NULL, defect_rate_pct numeric(5,2) NOT NULL""",
     None),
    ("order_channel_targets",
     "Monthly order-count targets per sales channel set by the commercial team.",
     """target_id serial PRIMARY KEY, month date NOT NULL, channel text NOT NULL, target_orders int NOT NULL""",
     None),
]

# --------------------------------------------------------------------------------------------
# value pools for generated columns: (table, column) first, then column name
POOLS_TC = {
    ("carts", "status"): ["open", "abandoned", "converted"],
    ("purchase_orders", "status"): ["draft", "sent", "received", "cancelled"],
    ("refund_requests", "status"): ["pending", "approved", "rejected"],
    ("time_off_requests", "status"): ["pending", "approved", "denied"],
    ("marketing_campaigns", "channel"): ["email", "search", "social", "display", "affiliate"],
    ("ad_spend_daily", "platform"): ["Google", "Meta", "TikTok", "LinkedIn"],
    ("payment_methods_saved", "method"): ["credit_card", "paypal", "bank_transfer"],
    ("carriers", "name"): ["UPS", "FedEx", "USPS", "DHL", "OnTrac", "LaserShip"],
    ("affiliates", "name"): ["DealHunters", "TechReviewHub", "CampLife Blog", "StyleDaily", "BookNook",
                             "FitFam", "HomeHacks", "GadgetGuru"],
    ("store_locations", "name"): ["Austin Pickup", "Seattle Store", "Denver Store", "Chicago Loop",
                                  "Boston Commons", "Miami Beach", "Phoenix Pickup", "Atlanta Midtown"],
    ("departments", "name"): ["Sales", "Operations", "Finance", "Support", "Marketing", "Legal", "IT", "HR"],
    ("product_bundles", "name"): ["Home Office Kit", "Camping Starter", "Skincare Trio", "Reader's Pack",
                                  "Fitness Bundle", "Kitchen Basics", "Travel Set", "Photo Kit"],
    ("marketing_campaigns", "name"): ["Spring Sale", "Back to School", "Black Friday", "Cyber Monday",
                                      "Summer Outdoors", "Holiday Gifts", "New Year Fitness",
                                      "Prime Days", "Loyalty Week", "Clearance"],
    ("product_tags", "tag"): ["eco-friendly", "bestseller", "new", "gift idea", "clearance", "premium",
                              "travel", "kids"],
    ("customer_segments_history", "old_segment"): ["Consumer", "Corporate", "Small Business"],
    ("customer_segments_history", "new_segment"): ["Consumer", "Corporate", "Small Business"],
    ("order_status_history", "old_status"): ["pending", "shipped"],
    ("order_status_history", "new_status"): ["shipped", "delivered", "cancelled"],
    ("ticket_messages", "sender"): ["customer", "agent"],
    ("training_sessions", "title"): ["Data Privacy", "Negotiation", "Forklift Safety", "Excel Advanced",
                                     "Customer Empathy", "Fraud Awareness", "Leadership 101"],
}
POOLS_C = {
    "status": ["open", "in_progress", "closed", "pending", "approved"],
    "priority": ["low", "medium", "high", "urgent"],
    "tier": ["Bronze", "Silver", "Gold", "Platinum"],
    "reason_code": ["fraud", "not_received", "duplicate", "product_unacceptable"],
    "txn_type": ["earn", "redeem"],
    "event_type": ["picked_up", "in_transit", "out_for_delivery", "delivered", "exception"],
    "outcome": ["restock", "scrap", "refurbish"],
    "region": ["West", "Midwest", "South", "Northeast"],
    "shift": ["morning", "evening", "night"],
    "certificate": ["ISO 9001", "ISO 14001", "FSC", "Fair Trade", "CE"],
    "attr_name": ["colour", "size", "material"],
    "attr_value": ["red", "blue", "black", "S", "M", "L", "cotton", "steel", "oak"],
    "quarter": [f"{y}-Q{q}" for y in (2025, 2026) for q in (1, 2, 3, 4)],
    "state": US_STATES, "city": CITIES, "location": CITIES,
    "currency": ["EUR", "GBP", "CAD", "JPY", "MXN"],
    "action": ["login", "update_price", "issue_refund", "export_report", "change_role"],
    "entity": ["order", "product", "customer", "coupon", "employee"],
    "role": ["account manager", "logistics", "quality", "billing"],
    "subject": ["Late delivery", "Damaged item", "Refund question", "Wrong size", "Payment failed",
                "Change address", "Coupon not working"],
    "reason": ["late delivery", "goodwill", "price match", "damaged item"],
    "sender": ["customer", "agent"],
    "channel": ["email", "search", "social", "display"],
    "platform": ["Google", "Meta", "TikTok"],
    "method": ["credit_card", "paypal", "bank_transfer"],
}
PROB_TRUE = {"paid": 0.6, "resolved": 0.55, "passed": 0.8, "opened": 0.35, "clicked": 0.08, "is_main": 0.3,
             "active": 0.7, "helpful": 0.75, "temperature_controlled": 0.3, "email_opt_in": 0.6,
             "sms_opt_in": 0.3}
ROWS = {  # hand-written tables: row counts (others: 40-120)
    "carts": 1500, "cart_items": 3000, "wishlists": 2500, "price_history": 1200, "product_images": 900,
    "bundle_products": 30, "product_bundles": 8, "supplier_contacts": 120, "supplier_invoices": 600,
    "purchase_orders": 400, "purchase_order_lines": 1600, "stock_movements": 1500,
    "order_status_history": 5000, "order_notes": 800, "shipment_tracking_events": 6000,
    "delivery_addresses": 2600, "gift_cards": 700, "store_credits": 500, "refund_requests": 900,
    "chargebacks": 150, "payment_methods_saved": 2200, "support_tickets": 2500, "ticket_messages": 7000,
    "satisfaction_surveys": 1400, "product_questions": 800, "product_answers": 700, "review_votes": 4000,
    "loyalty_accounts": 1400, "loyalty_transactions": 6000, "referrals": 300, "subscriptions": 400,
    "marketing_campaigns": 10, "campaign_coupons": 15, "email_sends": 8000, "ad_spend_daily": 2000,
    "customer_segments_history": 300, "customer_consents": 1800, "sales_targets": 300, "commissions": 4000,
    "employee_regions_history": 60, "departments": 8, "time_off_requests": 250, "training_sessions": 7,
    "training_attendance": 120, "warehouse_staff": 40, "warehouse_zones": 36, "bin_locations": 900,
    "carriers": 6, "shipping_rates": 30, "tax_rates": 15, "currency_rates": 400, "product_attributes": 900,
    "product_tags": 600, "category_managers": 24, "search_queries": 5000, "product_recommendations": 900,
    "fraud_flags": 350, "audit_log": 2000, "store_locations": 8, "store_pickups": 600, "affiliates": 8,
    "affiliate_orders": 1500, "supplier_certifications": 90, "supplier_ratings_history": 200,
    "quality_inspections": 700, "returns_inspections": 1200,
}
PG_TYPES = {"int": "int", "text": "text", "timestamp": "timestamp", "date": "date", "numeric": "numeric(12,2)",
            "boolean": "boolean"}


def _db_url(name: str) -> str:
    return re.sub(r"/[^/?]+(\?|$)", f"/{name}\\1", settings.database_url, count=1)


def enterprise_url() -> str:
    import os
    return os.getenv("ENTERPRISE_DATABASE_URL") or _db_url("sda_enterprise")


# --------------------------------------------------------------------------------------------
def table_specs(rng: random.Random) -> list[dict]:
    """name, comment, columns [(name, type)], fks [(col, ref_table)], pk (column or None)."""
    specs = []
    for name, comment, cols, fks in HARD_NEGATIVES:
        cols = [tuple(c.split()) for c in cols]
        fk = [tuple(f.split("->")) for f in fks]
        first = cols[0][0]
        pk = first if first.endswith("_id") and first not in {c for c, _ in fk} else None
        specs.append(dict(name=name, comment=comment, cols=cols, fks=fk, pk=pk))
    n_generic = TOTAL_TABLES - 15 - len(HARD_NEGATIVES) - len(OVERLAP)
    generic = []
    for d in DEPARTMENTS:
        root = f"{d}_records"
        for ent, comment in ENTITIES:
            name = f"{d}_{ent}"
            cols = [(f"{ent[:-1]}_id", "int"), ("title", "text"), ("status", "text"), ("created_on", "date"),
                    ("owner_employee_id", "int")]
            fks = [("owner_employee_id", "employees")] if rng.random() < 0.5 else []
            if name != root:
                cols.append(("record_id", "int"))
                fks.append(("record_id", root))
            generic.append(dict(name=name, comment=comment.format(d=d.replace("_", " ")), cols=cols, fks=fks,
                                pk=cols[0][0]))
    # keep every *_records root that another kept table points to
    rng.shuffle(generic)
    chosen = generic[:n_generic]
    names = {g["name"] for g in chosen}
    for g in chosen:
        for col, ref in list(g["fks"]):
            if ref.endswith("_records") and ref not in names:
                g["fks"].remove((col, ref))
                g["cols"] = [c for c in g["cols"] if c[0] != col]
    return specs + chosen


def _topo(specs):
    by = {s["name"]: s for s in specs}
    seen, out = set(), []
    def visit(n):
        if n in seen or n not in by:
            return
        seen.add(n)
        for _, ref in by[n]["fks"]:
            if ref != n:
                visit(ref)
        out.append(by[n])
    for s in specs:
        visit(s["name"])
    return out


def _rand_date(rng, a=START, b=END):
    return a + dt.timedelta(days=rng.randrange((b - a).days + 1))


def _value(rng, table, col, typ, i):
    pool = POOLS_TC.get((table, col)) or POOLS_C.get(col)
    if typ == "text":
        if pool:
            return rng.choice(pool) if (table, col) not in POOLS_TC or col not in ("name", "title") \
                else pool[i % len(pool)]
        if col in ("full_name", "name"):
            return f"{rng.choice(['Alex', 'Sam', 'Jordan', 'Taylor', 'Morgan', 'Casey', 'Riley'])} " \
                   f"{rng.choice(['Lee', 'Patel', 'Garcia', 'Smith', 'Nguyen', 'Kim', 'Brown'])}"
        if col == "code":
            return f"GC-{rng.randrange(10**6):06d}"
        if col == "zip":
            return f"{rng.randrange(10000, 99999)}"
        if col == "phone":
            return f"+1-555-{rng.randrange(1000, 9999)}"
        if col == "last_four":
            return f"{rng.randrange(10000):04d}"
        if col == "expires":
            return f"{rng.randrange(1, 13):02d}/{rng.randrange(26, 31)}"
        if col == "url":
            return f"https://cdn.example.com/img/{i}.jpg"
        if col == "street":
            return f"{rng.randrange(1, 9999)} {rng.choice(['Oak', 'Main', 'Pine', 'Elm', 'Lake'])} St"
        if col == "query_text":
            return rng.choice(["laptop", "tent", "running shoes", "face cream", "headphones", "novel",
                               "camera", "bike helmet", "frying pan", "desk chair"])
        if col == "title":
            return f"{table.replace('_', ' ').title()} #{i}"
        if col == "bin_code":
            return f"B-{rng.randrange(100):02d}-{rng.randrange(100):02d}"
        if col == "zone_code":
            return f"Z{i}"
        return rng.choice(["ok", "see attached", "follow up", "escalated", "n/a", "resolved by phone"])
    if typ == "int":
        if col in ("score",):
            return rng.choices([1, 2, 3, 4, 5], [5, 8, 15, 35, 37])[0]
        if col == "quantity":
            return rng.randrange(1, 6)
        if col == "points":
            return rng.randrange(10, 500)
        if col == "points_balance":
            return rng.randrange(0, 20000)
        if col == "frequency_days":
            return rng.choice([7, 14, 30, 60])
        if col in ("impressions",):
            return rng.randrange(1000, 200000)
        if col == "results_count":
            return rng.randrange(0, 80)
        return rng.randrange(1, 1000)
    if typ == "numeric":
        if col in ("rate",):
            return round(rng.uniform(0.0, 0.1), 4) if table == "tax_rates" else round(rng.uniform(1, 30), 2)
        if col == "usd_rate":
            return round(rng.uniform(0.005, 1.4), 4)
        if col in ("risk_score", "score"):
            return round(rng.random(), 2)
        if col == "rating":
            return round(rng.uniform(1, 5), 1)
        if col == "commission_pct":
            return rng.choice([3, 5, 7.5, 10])
        if col == "contract_rate":
            return round(rng.uniform(6, 15), 2)
        if col == "on_time_target":
            return rng.choice([90, 95, 97])
        if col == "max_weight_kg":
            return rng.choice([1, 5, 10, 20, 30])
        if col in ("budget",):
            return rng.choice([5000, 10000, 25000, 50000, 100000])
        if col in ("amount", "requested_amount", "price", "bundle_price", "initial_value"):
            return round(rng.uniform(5, 400), 2)
        if col == "balance":
            return round(rng.uniform(0, 150), 2)
        return round(rng.uniform(1, 1000), 2)
    if typ == "boolean":
        return rng.random() < PROB_TRUE.get(col, 0.5)
    if typ == "date":
        return _rand_date(rng)
    if typ == "timestamp":
        d = _rand_date(rng)
        return dt.datetime(d.year, d.month, d.day, rng.randrange(24), rng.randrange(60))
    raise ValueError(typ)


def _insert(cur, table, cols, rows):
    if not rows:
        return
    from psycopg2.extras import execute_values
    execute_values(cur, f'INSERT INTO "{table}" ({", ".join(cols)}) VALUES %s', rows, page_size=2000)


def build():
    rng = random.Random(SEED)
    src = settings.database_url
    base = re.search(r"/([^/?]+)(\?|$)", src).group(1)
    admin = psycopg2.connect(_db_url("postgres"))
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN (%s, 'sda_enterprise') "
                    "AND pid <> pg_backend_pid()", (base,))
        cur.execute("DROP DATABASE IF EXISTS sda_enterprise")
        cur.execute(f'CREATE DATABASE sda_enterprise TEMPLATE "{base}"')
    admin.close()

    conn = psycopg2.connect(enterprise_url())
    cur = conn.cursor()
    ids: dict[str, list[int]] = {}
    pk_of = {}
    for t in ("categories", "suppliers", "products", "customers", "employees", "coupons", "orders",
              "order_items", "payments", "reviews", "warehouses", "shipments", "returns"):
        pk = t[:-1] + "_id" if t not in ("categories", "order_items", "returns") else \
            {"categories": "category_id", "order_items": "order_item_id", "returns": "return_id"}[t]
        pk_of[t] = pk
        cur.execute(f"SELECT {pk} FROM {t}")
        ids[t] = [r[0] for r in cur.fetchall()]

    # ---- department / generic tables
    specs = _topo(table_specs(rng))
    for s in specs:
        cols_sql = []
        fk_cols = dict(s["fks"])
        for c, typ in s["cols"]:
            line = f"{c} {PG_TYPES[typ]}"
            if c == s["pk"]:
                line += " PRIMARY KEY"
            if c in fk_cols:
                ref = fk_cols[c]
                line += f" REFERENCES {ref}({pk_of.get(ref, c)})"
            cols_sql.append(line)
        cur.execute(f'CREATE TABLE "{s["name"]}" ({", ".join(cols_sql)})')
        cur.execute(f'COMMENT ON TABLE "{s["name"]}" IS %s', (s["comment"],))
        if s["pk"]:
            pk_of[s["name"]] = s["pk"]
        n = ROWS.get(s["name"], rng.randrange(40, 121))
        rows = []
        for i in range(1, n + 1):
            row = []
            for c, typ in s["cols"]:
                if c == s["pk"]:
                    row.append(i)
                elif c in fk_cols:
                    pool = ids.get(fk_cols[c]) or [None]
                    row.append(rng.choice(pool))
                else:
                    row.append(_value(rng, s["name"], c, typ, i - 1))
            rows.append(tuple(row))
        if s["name"] == "customer_consents":  # one row per customer
            seen, uniq = set(), []
            for r in rows:
                if r[0] not in seen:
                    seen.add(r[0])
                    uniq.append(r)
            rows = uniq
        _fixups(s["name"], [c for c, _ in s["cols"]], rows, rng)
        _insert(cur, s["name"], [c for c, _ in s["cols"]], rows)
        if s["pk"]:
            ids[s["name"]] = [r[0] for r in rows]
    # ---- overlap tables
    for name, comment, ddl, fill in OVERLAP:
        cur.execute(f"CREATE TABLE {name} ({ddl})")
        cur.execute(f"COMMENT ON TABLE {name} IS %s", (comment,))
        if fill:
            cur.execute(fill)
        else:
            _fill_overlap(cur, name, rng)
    conn.commit()
    cur.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public' "
                "AND table_type = 'BASE TABLE'")
    n = cur.fetchone()[0]
    cur.execute("ANALYZE")
    conn.commit()
    conn.close()
    print(f"sda_enterprise: {n} tables")
    assert n == TOTAL_TABLES, n


def _fixups(table, cols, rows, rng):
    """Make a few generated columns internally consistent (closed tickets have a closing time, ...)."""
    ix = {c: i for i, c in enumerate(cols)}
    for k, r in enumerate(rows):
        r = list(r)
        if table == "support_tickets":
            r[ix["closed_at"]] = None if rng.random() < 0.25 else r[ix["opened_at"]] + dt.timedelta(
                hours=rng.randrange(1, 240))
        if table in ("store_credits",) and "amount" in ix:
            r[ix["amount"]] = round(rng.uniform(5, 100), 2)
        if table == "subscriptions" and "cancelled_on" in ix:
            r[ix["cancelled_on"]] = None if rng.random() < 0.6 else r[ix["started_on"]] + dt.timedelta(
                days=rng.randrange(30, 300))
        if table == "employee_regions_history":
            r[ix["to_date"]] = r[ix["from_date"]] + dt.timedelta(days=rng.randrange(90, 700))
        if table == "marketing_campaigns":
            r[ix["end_date"]] = r[ix["start_date"]] + dt.timedelta(days=rng.randrange(7, 60))
        rows[k] = tuple(r)


def _fill_overlap(cur, name, rng):
    from psycopg2.extras import execute_values
    if name == "customer_addresses":
        cur.execute("SELECT customer_id, city, state FROM customers ORDER BY customer_id")
        rows = []
        for cid, city, state in cur.fetchall():
            street = f"{rng.randrange(1, 9999)} {rng.choice(['Oak', 'Main', 'Pine', 'Elm', 'Lake'])} St"
            rows.append((cid, "billing", street, city, state, f"{rng.randrange(10000, 99999)}", True))
            if rng.random() < 0.15:  # ships somewhere else (office, family, second home)
                st = rng.choice([s for s in US_STATES if s != state])
                rows.append((cid, "shipping", street, rng.choice(CITIES), st, f"{rng.randrange(10000, 99999)}", True))
                rows.append((cid, "shipping", street, city, state, f"{rng.randrange(10000, 99999)}", False))
            else:
                rows.append((cid, "shipping", street, city, state, f"{rng.randrange(10000, 99999)}", True))
        execute_values(cur, "INSERT INTO customer_addresses (customer_id, address_type, street, city, state, zip, "
                            "is_default) VALUES %s", rows)
    elif name == "invoices":
        cur.execute("""SELECT o.order_id, o.order_date, SUM(oi.quantity * oi.unit_price * (1 - oi.discount))
                       FROM orders o JOIN customers c ON c.customer_id = o.customer_id
                       JOIN order_items oi ON oi.order_id = o.order_id
                       WHERE c.segment IN ('Corporate', 'Small Business') AND o.status <> 'cancelled'
                       GROUP BY o.order_id, o.order_date ORDER BY o.order_id""")
        rows = []
        for oid, d, amount in cur.fetchall():
            amount = round(float(amount), 2)
            due = d + dt.timedelta(days=30)
            u = rng.random()
            if due < TODAY:      # past due: mostly paid, some overdue or partially paid
                status, paid = ("paid", amount) if u < 0.92 else ("overdue", 0.0) if u < 0.97 \
                    else ("partially_paid", round(amount / 2, 2))
            else:                # not yet due
                status, paid = ("paid", amount) if u < 0.3 else ("open", 0.0)
            rows.append((oid, d, due, amount, paid, status))
        execute_values(cur, "INSERT INTO invoices (order_id, invoice_date, due_date, amount_due, amount_paid, status) "
                            "VALUES %s", rows)
    elif name == "sales_team":
        cur.execute("SELECT employee_id, region FROM employees WHERE department = 'Sales' ORDER BY employee_id")
        rows = [(eid, f"SR{eid:03d}", f"{region} team", rng.choice([150000, 200000, 250000, 300000, 350000]))
                for eid, region in cur.fetchall()]
        execute_values(cur, "INSERT INTO sales_team VALUES %s", rows)
    elif name == "product_catalog_snapshot":
        cur.execute("SELECT product_id, name, list_price, launched_on FROM products "
                    "WHERE launched_on <= DATE '2025-01-01' ORDER BY product_id")
        rows = [(pid, nm, round(float(price) * rng.uniform(0.85, 1.05), 2), rng.random() < 0.95, dt.date(2025, 1, 1))
                for pid, nm, price, _ in cur.fetchall()]
        execute_values(cur, "INSERT INTO product_catalog_snapshot (product_id, name, list_price, is_active, "
                            "snapshot_date) VALUES %s", rows)
    elif name == "employee_directory":
        cur.execute("SELECT employee_id, first_name, last_name FROM employees ORDER BY employee_id")
        rows = [(eid, f"{f.lower()}.{l.lower()}@company.example", f"+1-555-{1000 + eid}", rng.choice(CITIES))
                for eid, f, l in cur.fetchall()]
        execute_values(cur, "INSERT INTO employee_directory VALUES %s", rows)
    elif name == "supplier_scorecards":
        cur.execute("SELECT supplier_id FROM suppliers ORDER BY 1")
        rows = [(sid, q, round(rng.uniform(75, 99.5), 2), round(rng.uniform(0.2, 6), 2))
                for (sid,) in cur.fetchall() for q in POOLS_C["quarter"][:7]]
        execute_values(cur, "INSERT INTO supplier_scorecards (supplier_id, quarter, on_time_pct, defect_rate_pct) "
                            "VALUES %s", rows)
    elif name == "order_channel_targets":
        rows = [(dt.date(y, m, 1), ch, rng.choice([300, 400, 500, 600]))
                for y in (2025, 2026) for m in range(1, 13) for ch in ("web", "mobile", "phone")]
        execute_values(cur, "INSERT INTO order_channel_targets (month, channel, target_orders) VALUES %s", rows)
    else:
        raise ValueError(name)


if __name__ == "__main__":
    build()
