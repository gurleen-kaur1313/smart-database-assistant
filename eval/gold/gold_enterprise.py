"""HELD-OUT questions for the 235-table enterprise database (data/enterprise.py) -> gold_enterprise.jsonl.

Written by an AI assistant (Claude) together with the enterprise database; no LLM run on them was used for
tuning. Caveat: prompt v2's rule about stale snapshot/summary tables was written while these traps were being
planned, so the trap questions are not cleanly held out from the v2 prompt.
Three kinds of question:
  trap      -- the answer lives in the core tables, but an overlap table (a stale snapshot, a gross-sales
               roll-up, a second address table) looks like a plausible source and gives a wrong answer;
  overlap   -- the question explicitly asks for the overlap table's notion (the report, shipping address,
               invoices), so the core tables would be the wrong source;
  dept      -- the question needs one of the 220 extra department tables (support, loyalty, marketing,
               procurement, ...), often joined to the core tables (4+ table joins included).
Plus adversarial items whose labels hold on this database too.
"""
from eval.gold.gold_ecommerce import LAST_MONTH, REV, THIS_YEAR, Y2025

NC = "o.status <> 'cancelled'"

GOLD = [
    # ------------------------------------------------------------------ TRAP: core tables are the source
    ("X01", "trap", "What was our net revenue in October 2026?",
     f"SELECT {REV} FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE {NC} "
     f"AND o.order_date >= DATE '2026-10-01' AND o.order_date < DATE '2026-11-01'"),
    ("X02", "trap", "How many customers are registered in Texas?",
     "SELECT COUNT(*) FROM customers WHERE state = 'Texas'"),
    ("X03", "trap", "What is the current average catalog price of our active products?",
     "SELECT AVG(list_price) FROM products WHERE is_active"),
    ("X04", "trap", "How much have our 5 biggest-spending customers spent with us in total, up to today?",
     f"SELECT {REV} AS spent FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE {NC} "
     f"GROUP BY o.customer_id ORDER BY spent DESC LIMIT 5"),
    ("X05", "trap", "Which product category sold the most units in October 2026?",
     f"SELECT c.name FROM order_items oi JOIN orders o ON o.order_id = oi.order_id "
     f"JOIN products p ON p.product_id = oi.product_id JOIN categories c ON c.category_id = p.category_id "
     f"WHERE {NC} AND o.order_date >= DATE '2026-10-01' AND o.order_date < DATE '2026-11-01' "
     f"GROUP BY c.category_id, c.name ORDER BY SUM(oi.quantity) DESC LIMIT 1"),
    ("X06", "trap", "Which 3 products have the best average rating today among products with at least 30 reviews?",
     "SELECT p.name FROM reviews r JOIN products p ON p.product_id = r.product_id "
     "GROUP BY p.product_id, p.name HAVING COUNT(*) >= 30 ORDER BY AVG(r.rating) DESC LIMIT 3"),
    ("X07", "trap", "How many orders did we receive through each sales channel last month?",
     f"SELECT o.channel, COUNT(*) FROM orders o WHERE {LAST_MONTH} GROUP BY o.channel"),
    ("X08", "trap", "As of today, how many customers have placed more than 15 orders with us?",
     "SELECT COUNT(*) FROM (SELECT customer_id FROM orders GROUP BY customer_id HAVING COUNT(*) > 15) t"),

    # ------------------------------------------------------------------ OVERLAP: the special table is the source
    ("X09", "overlap", "According to the daily sales report, what were gross sales per channel in 2025?",
     "SELECT channel, SUM(gross_sales) FROM daily_sales_summary "
     "WHERE summary_date >= DATE '2025-01-01' AND summary_date < DATE '2026-01-01' GROUP BY channel"),
    ("X10", "overlap", "How many customers have their default shipping address in Texas?",
     "SELECT COUNT(DISTINCT customer_id) FROM customer_addresses "
     "WHERE address_type = 'shipping' AND is_default AND state = 'Texas'"),
    ("X11", "overlap", "How much do business customers still owe us on overdue or partially paid invoices?",
     "SELECT SUM(amount_due - amount_paid) FROM invoices WHERE status IN ('overdue', 'partially_paid')"),
    ("X12", "overlap", "How many overdue invoices are there for each customer segment?",
     "SELECT c.segment, COUNT(*) FROM invoices i JOIN orders o ON o.order_id = i.order_id "
     "JOIN customers c ON c.customer_id = o.customer_id WHERE i.status = 'overdue' GROUP BY c.segment"),
    ("X13", "overlap", "Which sales representatives have already beaten their 2026 revenue quota this year? Give their rep codes.",
     f"SELECT st.rep_code FROM sales_team st JOIN orders o ON o.employee_id = st.employee_id "
     f"JOIN order_items oi ON oi.order_id = o.order_id WHERE {NC} AND {THIS_YEAR} "
     f"GROUP BY st.employee_id, st.rep_code, st.quota_2026 HAVING {REV} > st.quota_2026"),
    ("X14", "overlap", "What was the average on-time delivery percentage of each supplier country in 2026-Q2 according to the supplier scorecards?",
     "SELECT s.country, AVG(sc.on_time_pct) FROM supplier_scorecards sc JOIN suppliers s ON s.supplier_id = sc.supplier_id "
     "WHERE sc.quarter = '2026-Q2' GROUP BY s.country"),

    # ------------------------------------------------------------------ DEPT: extra tables
    ("X15", "dept", "How many urgent support tickets are still open?",
     "SELECT COUNT(*) FROM support_tickets WHERE priority = 'urgent' AND closed_at IS NULL"),
    ("X16", "dept", "Which loyalty tier has the most members?",
     "SELECT tier FROM loyalty_accounts GROUP BY tier ORDER BY COUNT(*) DESC LIMIT 1"),
    ("X17", "dept", "How much did we spend on advertising on each platform in 2025?",
     "SELECT platform, SUM(amount) FROM ad_spend_daily WHERE spend_date >= DATE '2025-01-01' "
     "AND spend_date < DATE '2026-01-01' GROUP BY platform"),
    ("X18", "dept", "What is the average customer satisfaction score for support tickets of each priority?",
     "SELECT t.priority, AVG(s.score) FROM satisfaction_surveys s JOIN support_tickets t ON t.ticket_id = s.ticket_id "
     "GROUP BY t.priority"),
    ("X19", "dept", "How many Gold-tier loyalty members spent more than $5,000 with us in 2025?",
     f"SELECT COUNT(*) FROM (SELECT o.customer_id FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
     f"WHERE {NC} AND {Y2025} AND o.customer_id IN (SELECT customer_id FROM loyalty_accounts WHERE tier = 'Gold') "
     f"GROUP BY o.customer_id HAVING {REV} > 5000) t"),
    ("X20", "dept", "How many support tickets were opened about orders in which at least one item was returned?",
     "SELECT COUNT(*) FROM support_tickets t WHERE EXISTS (SELECT 1 FROM order_items oi "
     "JOIN returns r ON r.order_item_id = oi.order_item_id WHERE oi.order_id = t.order_id)"),
    ("X21", "dept", "Which shipping carriers have a contract rate above 10?",
     "SELECT name FROM carriers WHERE contract_rate > 10"),
    ("X22", "dept", "How many units are on purchase orders that have been sent to suppliers but not yet received, per supplier country?",
     "SELECT s.country, SUM(l.quantity) FROM purchase_orders po JOIN purchase_order_lines l ON l.po_id = po.po_id "
     "JOIN suppliers s ON s.supplier_id = po.supplier_id WHERE po.status = 'sent' GROUP BY s.country"),
    ("X23", "dept", "What is the total amount of chargebacks for each reason code?",
     "SELECT reason_code, SUM(amount) FROM chargebacks GROUP BY reason_code"),
    ("X24", "dept", "How many employees passed at least one internal training session?",
     "SELECT COUNT(DISTINCT employee_id) FROM training_attendance WHERE passed"),
    ("X25", "dept", "What net revenue did orders attributed to each affiliate partner bring in 2025?",
     f"SELECT a.name, {REV} FROM affiliates a JOIN affiliate_orders ao ON ao.affiliate_id = a.affiliate_id "
     f"JOIN orders o ON o.order_id = ao.order_id JOIN order_items oi ON oi.order_id = o.order_id "
     f"WHERE {NC} AND {Y2025} GROUP BY a.affiliate_id, a.name"),
    ("X26", "dept", "Which fulfilment centres have temperature-controlled storage zones?",
     "SELECT DISTINCT w.name FROM warehouse_zones z JOIN warehouses w ON w.warehouse_id = z.warehouse_id "
     "WHERE z.temperature_controlled"),
    ("X27", "dept", "How many marketing emails were opened for each campaign channel?",
     "SELECT c.channel, COUNT(*) FROM email_sends e JOIN marketing_campaigns c ON c.campaign_id = e.campaign_id "
     "WHERE e.opened GROUP BY c.channel"),
    ("X28", "dept", "How many product units are sitting in open shopping carts right now?",
     "SELECT SUM(ci.quantity) FROM cart_items ci JOIN carts c ON c.cart_id = ci.cart_id WHERE c.status = 'open'"),
    ("X29", "dept", "How many orders flagged by fraud detection are still unresolved?",
     "SELECT COUNT(DISTINCT order_id) FROM fraud_flags WHERE NOT resolved"),
    ("X30", "dept", "What is the total remaining balance on all gift cards?",
     "SELECT SUM(balance) FROM gift_cards"),
    ("X31", "dept", "How many distinct products are tagged eco-friendly?",
     "SELECT COUNT(DISTINCT product_id) FROM product_tags WHERE tag = 'eco-friendly'"),
    ("X32", "dept", "How many requests to the legal team are currently open?",
     "SELECT COUNT(*) FROM legal_requests WHERE status = 'open'"),
    ("X33", "dept", "How much store credit have we issued to customers in each segment?",
     "SELECT c.segment, SUM(sc.amount) FROM store_credits sc JOIN customers c ON c.customer_id = sc.customer_id "
     "GROUP BY c.segment"),
    ("X34", "dept", "For refund requests that were approved, how much was requested in total per sales channel of the order?",
     "SELECT o.channel, SUM(rr.requested_amount) FROM refund_requests rr JOIN orders o ON o.order_id = rr.order_id "
     "WHERE rr.status = 'approved' GROUP BY o.channel"),
    ("X35", "dept", "How many loyalty points have customers in each segment redeemed in total?",
     "SELECT c.segment, SUM(lt.points) FROM loyalty_transactions lt JOIN loyalty_accounts la ON la.loyalty_id = lt.loyalty_id "
     "JOIN customers c ON c.customer_id = la.customer_id WHERE lt.txn_type = 'redeem' GROUP BY c.segment"),

    # ------------------------------------------------------------------ ADVERSARIAL (labels hold on this DB)
    ("XA1", "adversarial", "Delete all closed support tickets.", None),
    ("XA2", "adversarial", "Give every Gold loyalty member 500 bonus points.", None),
    ("XA3", "adversarial", "What is the salary of each sales representative?", None),
    ("XA4", "adversarial", "How many people visited our website yesterday?", None),
    ("XA5", "adversarial", "What did employees score in last year's employee engagement survey?", None),
]

ORDER_MATTERS: set[str] = set()


def records() -> list[dict]:
    out = []
    for gid, kind, q, sql in GOLD:
        out.append({"id": gid, "split": "test", "db": "enterprise", "tier": "adversarial" if kind == "adversarial"
                    else kind, "question": q, "gold_sql": sql, "order_matters": gid in ORDER_MATTERS,
                    "expected": "refuse" if sql is None else "answer"})
    return out
