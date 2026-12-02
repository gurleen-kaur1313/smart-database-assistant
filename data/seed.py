"""Create the e-commerce schema and fill it with deterministic synthetic data.

Usage:  python -m data.seed            (uses DATABASE_URL from .env)

The generator is seeded, so every team member (and the grader) gets the same
rows and therefore the same gold answers. Data runs from 2024-01-01 up to
DATA_END so that relative-date questions ("last month", "this year") have rows.
"""
from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

from sda.config import settings

SEED = 42
DATA_START = dt.date(2024, 1, 1)
DATA_END = dt.date(2026, 11, 15)

STATES = {
    "California": ["Los Angeles", "San Francisco", "San Diego", "San Jose"],
    "Texas": ["Houston", "Austin", "Dallas"],
    "New York": ["New York", "Buffalo", "Albany"],
    "Florida": ["Miami", "Orlando", "Tampa"],
    "Illinois": ["Chicago", "Springfield"],
    "Washington": ["Seattle", "Spokane"],
    "Massachusetts": ["Boston", "Cambridge"],
    "Georgia": ["Atlanta", "Savannah"],
    "Ohio": ["Columbus", "Cleveland"],
    "Colorado": ["Denver", "Boulder"],
}
STATE_WEIGHTS = [18, 12, 12, 10, 8, 7, 6, 6, 6, 5]
REGION_OF_STATE = {
    "California": "West", "Washington": "West", "Colorado": "West",
    "Texas": "South", "Florida": "South", "Georgia": "South",
    "Illinois": "Midwest", "Ohio": "Midwest",
    "New York": "Northeast", "Massachusetts": "Northeast",
}
FIRST = ["James", "Mary", "Robert", "Patricia", "John", "Jennifer", "Michael", "Linda", "David",
         "Elizabeth", "Wei", "Priya", "Carlos", "Fatima", "Hiro", "Aisha", "Lucas", "Sofia",
         "Arjun", "Mei", "Omar", "Elena", "Noah", "Zara", "Ethan", "Chloe", "Ravi", "Ana"]
LAST = ["Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis", "Patel",
        "Kim", "Nguyen", "Chen", "Lopez", "Singh", "Khan", "Martin", "Lee", "Clark", "Lewis",
        "Walker", "Hall", "Young", "Allen", "Wright", "Scott", "Green", "Baker", "Adams"]

CATEGORY_TREE = {
    "Electronics": ["Laptops", "Phones", "Audio", "Cameras"],
    "Home & Kitchen": ["Cookware", "Furniture", "Appliances"],
    "Sports & Outdoors": ["Fitness", "Camping", "Cycling"],
    "Books": ["Fiction", "Non-fiction", "Children's Books"],
    "Clothing": ["Men's Clothing", "Women's Clothing", "Shoes"],
    "Beauty": ["Skincare", "Fragrance"],
}
PRICE_RANGE = {
    "Laptops": (600, 2500), "Phones": (200, 1300), "Audio": (30, 450), "Cameras": (250, 2000),
    "Cookware": (20, 300), "Furniture": (80, 1500), "Appliances": (40, 900),
    "Fitness": (15, 700), "Camping": (20, 500), "Cycling": (30, 2200),
    "Fiction": (8, 30), "Non-fiction": (10, 45), "Children's Books": (6, 25),
    "Men's Clothing": (15, 180), "Women's Clothing": (15, 220), "Shoes": (40, 250),
    "Skincare": (8, 120), "Fragrance": (25, 200),
}
ADJ = ["Pro", "Ultra", "Classic", "Eco", "Smart", "Compact", "Deluxe", "Essential", "Prime", "Max"]
NOUN = {
    "Laptops": "Laptop", "Phones": "Phone", "Audio": "Headphones", "Cameras": "Camera",
    "Cookware": "Pan Set", "Furniture": "Desk", "Appliances": "Blender", "Fitness": "Dumbbells",
    "Camping": "Tent", "Cycling": "Bike", "Fiction": "Novel", "Non-fiction": "Guide",
    "Children's Books": "Storybook", "Men's Clothing": "Jacket", "Women's Clothing": "Dress",
    "Shoes": "Sneakers", "Skincare": "Serum", "Fragrance": "Eau de Parfum",
}
SUPPLIER_COUNTRIES = ["USA", "China", "Germany", "Japan", "India", "Mexico", "Vietnam", "Italy"]
CARRIERS = ["UPS", "FedEx", "USPS", "DHL"]
RETURN_REASONS = ["damaged", "wrong_item", "not_as_described", "changed_mind", "late_delivery"]
PAY_METHODS = ["credit_card", "paypal", "gift_card", "bank_transfer"]


def rand_date(rng: random.Random, start: dt.date, end: dt.date) -> dt.date:
    return start + dt.timedelta(days=rng.randint(0, (end - start).days))


def generate(rng: random.Random) -> dict[str, list[tuple]]:
    data: dict[str, list[tuple]] = {}

    # categories
    cats, cat_id, leaf_ids = [], 0, {}
    for parent, children in CATEGORY_TREE.items():
        cat_id += 1
        pid = cat_id
        cats.append((pid, parent, None))
        for child in children:
            cat_id += 1
            cats.append((cat_id, child, pid))
            leaf_ids[child] = cat_id
    data["categories"] = cats

    # suppliers
    sups = []
    for i in range(1, 41):
        name = f"{rng.choice(['Global', 'Prime', 'Apex', 'Blue', 'Nova', 'Summit', 'Pacific', 'Atlas'])} " \
               f"{rng.choice(['Supply', 'Goods', 'Trading', 'Manufacturing', 'Imports', 'Industries'])} {i}"
        country = rng.choice(SUPPLIER_COUNTRIES)
        sups.append((i, name, country, f"sales{i}@supplier{i}.example.com", round(rng.uniform(2.5, 5.0), 1)))
    data["suppliers"] = sups

    # products
    prods, leaf_names = [], list(leaf_ids)
    for i in range(1, 301):
        leaf = leaf_names[(i - 1) % len(leaf_names)] if i <= 36 else rng.choice(leaf_names)
        lo, hi = PRICE_RANGE[leaf]
        name = f"{rng.choice(ADJ)} {NOUN[leaf]} {100 + i}"
        prods.append((i, name, leaf_ids[leaf], round(rng.uniform(lo, hi), 2), rng.random() > 0.08,
                      rand_date(rng, dt.date(2022, 1, 1), dt.date(2026, 6, 30))))
    data["products"] = prods
    price = {p[0]: p[3] for p in prods}
    launched = {p[0]: p[5] for p in prods}

    # product_suppliers: every product has one primary supplier and 0-2 secondary ones
    ps = []
    for pid in price:
        chosen = rng.sample(range(1, 41), rng.choice([1, 1, 2, 3]))
        for j, sid in enumerate(chosen):
            ps.append((pid, sid, j == 0, rng.randint(3, 45)))
    data["product_suppliers"] = ps

    # customers
    custs = []
    states, weights = list(STATES), STATE_WEIGHTS
    for i in range(1, 2001):
        fn, ln = rng.choice(FIRST), rng.choice(LAST)
        st = rng.choices(states, weights)[0]
        custs.append((i, fn, ln, f"{fn.lower()}.{ln.lower()}{i}@mail.example.com",
                      rng.choice(STATES[st]), st, "USA",
                      rng.choices(["Consumer", "Corporate", "Small Business"], [60, 25, 15])[0],
                      rand_date(rng, dt.date(2023, 1, 1), DATA_END)))
    data["customers"] = custs
    signup = {c[0]: c[8] for c in custs}
    cust_state = {c[0]: c[5] for c in custs}

    # employees: 4 regional managers + 36 reps + 1 VP
    emps = [(1, "Grace", "Hopper", "VP of Sales", "Sales", "Northeast", None, dt.date(2018, 3, 1))]
    regions = ["West", "Midwest", "South", "Northeast"]
    for r_i, region in enumerate(regions):
        emps.append((2 + r_i, rng.choice(FIRST), rng.choice(LAST), "Regional Sales Manager", "Sales",
                     region, 1, rand_date(rng, dt.date(2018, 6, 1), dt.date(2021, 1, 1))))
    for i in range(6, 42):
        region = regions[(i - 6) % 4]
        emps.append((i, rng.choice(FIRST), rng.choice(LAST), "Sales Representative", "Sales", region,
                     2 + regions.index(region), rand_date(rng, dt.date(2019, 1, 1), dt.date(2025, 6, 1))))
    for i in range(42, 51):
        emps.append((i, rng.choice(FIRST), rng.choice(LAST),
                     rng.choice(["Support Specialist", "Analyst", "Logistics Coordinator"]),
                     rng.choice(["Support", "Operations", "Finance"]), rng.choice(regions), 1,
                     rand_date(rng, dt.date(2019, 1, 1), dt.date(2026, 1, 1))))
    data["employees"] = emps
    reps_by_region = {r: [e[0] for e in emps if e[3] == "Sales Representative" and e[5] == r] for r in regions}
    rep_hire = {e[0]: e[7] for e in emps}

    # coupons
    coups = []
    for i in range(1, 31):
        start = rand_date(rng, DATA_START, dt.date(2026, 9, 1))
        coups.append((i, f"SAVE{i:02d}{rng.choice(['SPRING', 'SUMMER', 'FALL', 'WINTER', 'VIP'])}",
                      rng.choice([5, 10, 15, 20, 25]), start, start + dt.timedelta(days=rng.randint(14, 90))))
    data["coupons"] = coups

    # orders + items + payments + shipments + returns
    orders, items, pays, ships, rets = [], [], [], [], []
    activity = {c: rng.choice([0.2, 0.5, 1, 1, 2, 3]) for c in signup}  # heterogeneous buyers
    cust_ids = list(signup)
    cust_w = [activity[c] for c in cust_ids]
    oid = iid = pay_id = ship_id = ret_id = 0
    total_days = (DATA_END - DATA_START).days
    while oid < 20000:
        cid = rng.choices(cust_ids, cust_w)[0]
        # orders grow over time (business growth) + Nov/Dec seasonality
        d = DATA_START + dt.timedelta(days=int(total_days * (rng.random() ** 0.8)))
        if d < signup[cid]:
            continue
        oid += 1
        channel = rng.choices(["web", "mobile", "phone"], [55, 35, 10])[0]
        region = REGION_OF_STATE[cust_state[cid]]
        rep = None
        if channel == "phone" or rng.random() < 0.6:
            eligible = [e for e in reps_by_region[region] if rep_hire[e] <= d] or reps_by_region[region]
            rep = rng.choice(eligible)
        coupon = None
        valid = [c for c in coups if c[3] <= d <= c[4]]
        if valid and rng.random() < 0.3:
            coupon = rng.choice(valid)[0]
        age = (DATA_END - d).days
        if age < 3:
            status = rng.choice(["pending", "pending", "shipped"])
        elif age < 10:
            status = rng.choices(["shipped", "delivered", "cancelled"], [50, 45, 5])[0]
        else:
            status = rng.choices(["delivered", "cancelled"], [94, 6])[0]
        orders.append((oid, cid, rep, coupon, d, status, channel))

        order_total = 0.0
        line_ids = []
        for pid in rng.sample(list(price), rng.choices([1, 2, 3, 4, 5], [40, 28, 17, 10, 5])[0]):
            if launched[pid] > d:
                continue
            iid += 1
            qty = rng.choices([1, 2, 3, 4], [70, 18, 8, 4])[0]
            unit = round(price[pid] * rng.uniform(0.9, 1.05), 2)
            disc = rng.choices([0, 0.05, 0.1, 0.2], [70, 12, 12, 6])[0]
            items.append((iid, oid, pid, qty, unit, disc))
            order_total += qty * unit * (1 - disc)
            line_ids.append((iid, qty * unit * (1 - disc)))
        if not line_ids:  # all sampled products launched later: give it a valid one
            pid = rng.choice([p for p in price if launched[p] <= d])
            iid += 1
            items.append((iid, oid, pid, 1, price[pid], 0))
            order_total = price[pid]
            line_ids.append((iid, price[pid]))

        paid_at = dt.datetime.combine(d, dt.time(rng.randint(0, 23), rng.randint(0, 59)))
        method = rng.choices(PAY_METHODS, [60, 25, 8, 7])[0]
        if rng.random() < 0.04:  # failed first attempt, then retried
            pay_id += 1
            pays.append((pay_id, oid, method, round(order_total, 2), paid_at, "failed"))
            paid_at += dt.timedelta(minutes=rng.randint(2, 90))
        pay_id += 1
        pays.append((pay_id, oid, method, round(order_total, 2), paid_at,
                     "refunded" if status == "cancelled" else "completed"))

        if status in ("shipped", "delivered"):
            ship_id += 1
            shipped = d + dt.timedelta(days=rng.randint(0, 3))
            delivered = shipped + dt.timedelta(days=rng.randint(1, 9)) if status == "delivered" else None
            if delivered and delivered > DATA_END:
                delivered = DATA_END
            ships.append((ship_id, oid, rng.randint(1, 6), rng.choice(CARRIERS), shipped, delivered))
            if status == "delivered":
                for li, amt in line_ids:
                    if rng.random() < 0.05:
                        ret_id += 1
                        rets.append((ret_id, li, rng.choices(RETURN_REASONS, [25, 15, 25, 25, 10])[0],
                                     round(amt, 2), delivered + dt.timedelta(days=rng.randint(1, 30))))
    data["orders"], data["order_items"], data["payments"] = orders, items, pays
    data["shipments"], data["returns"] = ships, rets

    # reviews: only for products the customer actually bought
    bought = {}
    order_meta = {o[0]: (o[1], o[4]) for o in orders}
    for it in items:
        cid, d = order_meta[it[1]]
        bought.setdefault((cid, it[2]), d)
    revs, rid = [], 0
    for (cid, pid), d in bought.items():
        if rng.random() < 0.18:
            rid += 1
            rating = rng.choices([1, 2, 3, 4, 5], [6, 8, 16, 35, 35])[0]
            text = None if rng.random() < 0.3 else rng.choice(
                ["Great value", "Would buy again", "Not as expected", "Broke after a week",
                 "Excellent quality", "Okay for the price", "Fast delivery"])
            revs.append((rid, pid, cid, rating, text, min(d + dt.timedelta(days=rng.randint(3, 40)), DATA_END)))
    data["reviews"] = revs

    # warehouses + inventory
    whs = [(1, "West Coast DC", "Reno", "Nevada"), (2, "Pacific NW DC", "Tacoma", "Washington"),
           (3, "Central DC", "Columbus", "Ohio"), (4, "Southern DC", "Dallas", "Texas"),
           (5, "Southeast DC", "Atlanta", "Georgia"), (6, "Northeast DC", "Newark", "New Jersey")]
    data["warehouses"] = whs
    data["inventory"] = [(w[0], pid, rng.randint(0, 400), rng.choice([10, 20, 25, 50]))
                         for w in whs for pid in price if rng.random() < 0.85]
    return data


INSERT_ORDER = ["categories", "suppliers", "products", "product_suppliers", "customers", "employees",
                "coupons", "orders", "order_items", "payments", "reviews", "warehouses", "inventory",
                "shipments", "returns"]


def schema_sql(schema: str) -> str:
    """schema.sql targets `public`. For any other schema only that schema is dropped and recreated."""
    sql = (Path(__file__).parent / "schema.sql").read_text()
    if schema == "public":
        return sql
    sql = sql.replace("DROP SCHEMA IF EXISTS public CASCADE;", f'DROP SCHEMA IF EXISTS "{schema}" CASCADE;')
    sql = sql.replace("CREATE SCHEMA public;", f'CREATE SCHEMA "{schema}";\nSET search_path TO "{schema}";')
    return sql


def main(database_url: str | None = None, schema: str | None = None) -> None:
    rng = random.Random(SEED)
    data = generate(rng)
    schema = schema or settings.db_schema
    conn = psycopg2.connect(database_url or settings.database_url)
    with conn, conn.cursor() as cur:
        cur.execute(schema_sql(schema))
        for table in INSERT_ORDER:
            rows = data[table]
            execute_values(cur, f"INSERT INTO {table} VALUES %s", rows, page_size=2000)
            print(f"  {table:<18} {len(rows):>6} rows")
        # keep SERIAL sequences in sync with the explicit ids we inserted
        cur.execute("""
            SELECT table_name, column_name FROM information_schema.columns
            WHERE table_schema=%s AND column_default LIKE 'nextval%%'""", (schema,))
        for t, c in cur.fetchall():
            cur.execute(f"SELECT setval(pg_get_serial_sequence('{t}','{c}'), (SELECT MAX({c}) FROM {t}))")
        cur.execute("ANALYZE")
    conn.close()
    print("Seeded database.")


if __name__ == "__main__":
    main()
