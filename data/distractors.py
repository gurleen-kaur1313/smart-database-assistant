"""Distractor tables for the schema-scaling experiment.

The base schema (15 tables) is grown to 30 / 60 / 120 / 240 tables by adding
tables that a real company database would plausibly contain. The first block is
hand-written *hard negatives*: tables that share vocabulary with the core tables
(supplier_invoices, cart_items, order_status_history, price_history, ...) and FK
into them, so they compete for retrieval slots and add graph edges. The remainder
is generated from department templates.

Deliberately NOT included (to keep the adversarial gold labels valid): salaries /
payroll, product cost or margin, and website visit/session tables.

The distractors only exist in the in-memory Schema used for retrieval and prompting;
gold queries never touch them, so execution still runs on the base database.
"""
from __future__ import annotations

import random

from sda.schema import Column, ForeignKey, Schema, Table

# name, comment, columns ("name type"), foreign keys ("col->table")
HARD_NEGATIVES = [
    ("carts", "Open shopping carts on the website.", ["cart_id int", "customer_id int", "created_at timestamp", "status text"], ["customer_id->customers"]),
    ("cart_items", "Products currently sitting in a shopping cart (not yet purchased).", ["cart_item_id int", "cart_id int", "product_id int", "quantity int", "added_at timestamp"], ["cart_id->carts", "product_id->products"]),
    ("wishlists", "Products customers saved for later.", ["wishlist_id int", "customer_id int", "product_id int", "added_on date"], ["customer_id->customers", "product_id->products"]),
    ("price_history", "Historical catalog price changes of products.", ["price_change_id int", "product_id int", "old_price numeric", "new_price numeric", "changed_on date"], ["product_id->products"]),
    ("product_images", "Image URLs shown on product pages.", ["image_id int", "product_id int", "url text", "is_main boolean"], ["product_id->products"]),
    ("product_bundles", "Bundles that group several products sold together.", ["bundle_id int", "name text", "bundle_price numeric", "active boolean"], []),
    ("bundle_products", "Products contained in each bundle.", ["bundle_id int", "product_id int", "quantity int"], ["bundle_id->product_bundles", "product_id->products"]),
    ("supplier_contacts", "People to contact at each supplier.", ["contact_id int", "supplier_id int", "full_name text", "phone text", "role text"], ["supplier_id->suppliers"]),
    ("supplier_invoices", "Invoices received from suppliers for stock purchases.", ["invoice_id int", "supplier_id int", "invoice_date date", "total_due numeric", "paid boolean"], ["supplier_id->suppliers"]),
    ("purchase_orders", "Stock purchase orders the company places with suppliers.", ["po_id int", "supplier_id int", "warehouse_id int", "ordered_on date", "status text"], ["supplier_id->suppliers", "warehouse_id->warehouses"]),
    ("purchase_order_lines", "Products and quantities on each purchase order to a supplier.", ["po_line_id int", "po_id int", "product_id int", "quantity int", "unit_cost_estimate numeric"], ["po_id->purchase_orders", "product_id->products"]),
    ("stock_movements", "Inbound and outbound stock transfers between warehouses.", ["movement_id int", "product_id int", "from_warehouse_id int", "to_warehouse_id int", "quantity int", "moved_at timestamp"], ["product_id->products", "from_warehouse_id->warehouses", "to_warehouse_id->warehouses"]),
    ("order_status_history", "Every status change of an order with timestamp.", ["history_id int", "order_id int", "old_status text", "new_status text", "changed_at timestamp"], ["order_id->orders"]),
    ("order_notes", "Free-text notes added to orders by staff.", ["note_id int", "order_id int", "employee_id int", "note text", "created_at timestamp"], ["order_id->orders", "employee_id->employees"]),
    ("shipment_tracking_events", "Carrier tracking scans for shipments.", ["event_id int", "shipment_id int", "location text", "event_type text", "scanned_at timestamp"], ["shipment_id->shipments"]),
    ("delivery_addresses", "Saved shipping addresses of customers.", ["address_id int", "customer_id int", "street text", "city text", "state text", "zip text"], ["customer_id->customers"]),
    ("gift_cards", "Gift cards sold and their remaining balance.", ["gift_card_id int", "code text", "initial_value numeric", "balance numeric", "purchased_by int"], ["purchased_by->customers"]),
    ("store_credits", "Store credit issued to customers, e.g. after a complaint.", ["credit_id int", "customer_id int", "amount numeric", "issued_on date", "reason text"], ["customer_id->customers"]),
    ("refund_requests", "Customer requests for a refund awaiting approval.", ["request_id int", "order_id int", "requested_amount numeric", "status text", "requested_at timestamp"], ["order_id->orders"]),
    ("chargebacks", "Disputed card payments reversed by the bank.", ["chargeback_id int", "payment_id int", "amount numeric", "reason_code text", "opened_on date"], ["payment_id->payments"]),
    ("payment_methods_saved", "Payment methods customers saved to their account.", ["saved_method_id int", "customer_id int", "method text", "last_four text", "expires text"], ["customer_id->customers"]),
    ("support_tickets", "Customer service tickets.", ["ticket_id int", "customer_id int", "order_id int", "subject text", "priority text", "opened_at timestamp", "closed_at timestamp"], ["customer_id->customers", "order_id->orders"]),
    ("ticket_messages", "Messages exchanged on a support ticket.", ["message_id int", "ticket_id int", "sender text", "body text", "sent_at timestamp"], ["ticket_id->support_tickets"]),
    ("satisfaction_surveys", "Post-support satisfaction survey answers (1-5).", ["survey_id int", "ticket_id int", "score int", "comment text"], ["ticket_id->support_tickets"]),
    ("product_questions", "Questions customers ask on product pages.", ["question_id int", "product_id int", "customer_id int", "question text", "asked_at timestamp"], ["product_id->products", "customer_id->customers"]),
    ("product_answers", "Answers to product page questions.", ["answer_id int", "question_id int", "employee_id int", "answer text"], ["question_id->product_questions", "employee_id->employees"]),
    ("review_votes", "Helpful / not helpful votes on product reviews.", ["vote_id int", "review_id int", "customer_id int", "helpful boolean"], ["review_id->reviews", "customer_id->customers"]),
    ("loyalty_accounts", "Loyalty programme membership and tier per customer.", ["loyalty_id int", "customer_id int", "tier text", "points_balance int", "joined_on date"], ["customer_id->customers"]),
    ("loyalty_transactions", "Points earned or redeemed, linked to orders.", ["txn_id int", "loyalty_id int", "order_id int", "points int", "txn_type text"], ["loyalty_id->loyalty_accounts", "order_id->orders"]),
    ("referrals", "Customers referring other customers.", ["referral_id int", "referrer_id int", "referred_id int", "referred_on date"], ["referrer_id->customers", "referred_id->customers"]),
    ("subscriptions", "Recurring delivery subscriptions for a product.", ["subscription_id int", "customer_id int", "product_id int", "frequency_days int", "started_on date", "cancelled_on date"], ["customer_id->customers", "product_id->products"]),
    ("marketing_campaigns", "Marketing campaigns and their budgets.", ["campaign_id int", "name text", "channel text", "budget numeric", "start_date date", "end_date date"], []),
    ("campaign_coupons", "Which coupons were distributed by which campaign.", ["campaign_id int", "coupon_id int"], ["campaign_id->marketing_campaigns", "coupon_id->coupons"]),
    ("email_sends", "Marketing emails sent to customers.", ["send_id int", "campaign_id int", "customer_id int", "sent_at timestamp", "opened boolean", "clicked boolean"], ["campaign_id->marketing_campaigns", "customer_id->customers"]),
    ("ad_spend_daily", "Daily advertising spend per campaign and platform.", ["spend_id int", "campaign_id int", "platform text", "spend_date date", "amount numeric", "impressions int"], ["campaign_id->marketing_campaigns"]),
    ("customer_segments_history", "History of segment changes per customer.", ["id int", "customer_id int", "old_segment text", "new_segment text", "changed_on date"], ["customer_id->customers"]),
    ("customer_consents", "Marketing consent flags per customer.", ["customer_id int", "email_opt_in boolean", "sms_opt_in boolean", "updated_at timestamp"], ["customer_id->customers"]),
    ("sales_targets", "Quarterly sales targets per sales representative.", ["target_id int", "employee_id int", "quarter text", "target_amount numeric"], ["employee_id->employees"]),
    ("commissions", "Sales commission earned by representatives per order.", ["commission_id int", "employee_id int", "order_id int", "commission_amount numeric"], ["employee_id->employees", "order_id->orders"]),
    ("employee_regions_history", "Past region assignments of employees.", ["id int", "employee_id int", "region text", "from_date date", "to_date date"], ["employee_id->employees"]),
    ("departments", "Company departments and their heads.", ["department_id int", "name text", "head_employee_id int"], ["head_employee_id->employees"]),
    ("time_off_requests", "Employee vacation and leave requests.", ["request_id int", "employee_id int", "start_date date", "end_date date", "status text"], ["employee_id->employees"]),
    ("training_sessions", "Internal staff training sessions.", ["session_id int", "title text", "held_on date", "trainer_id int"], ["trainer_id->employees"]),
    ("training_attendance", "Which employees attended which training.", ["session_id int", "employee_id int", "passed boolean"], ["session_id->training_sessions", "employee_id->employees"]),
    ("warehouse_staff", "Employees assigned to each warehouse.", ["warehouse_id int", "employee_id int", "shift text"], ["warehouse_id->warehouses", "employee_id->employees"]),
    ("warehouse_zones", "Storage zones / aisles inside warehouses.", ["zone_id int", "warehouse_id int", "zone_code text", "temperature_controlled boolean"], ["warehouse_id->warehouses"]),
    ("bin_locations", "Bin location of a product inside a warehouse zone.", ["bin_id int", "zone_id int", "product_id int", "bin_code text"], ["zone_id->warehouse_zones", "product_id->products"]),
    ("carriers", "Shipping carriers we have contracts with.", ["carrier_id int", "name text", "contract_rate numeric", "on_time_target numeric"], []),
    ("shipping_rates", "Shipping price table by carrier and weight band.", ["rate_id int", "carrier_id int", "max_weight_kg numeric", "price numeric"], ["carrier_id->carriers"]),
    ("tax_rates", "Sales tax rate by US state.", ["state text", "rate numeric"], []),
    ("currency_rates", "Daily currency exchange rates.", ["rate_date date", "currency text", "usd_rate numeric"], []),
    ("product_attributes", "Extra product attributes such as colour or size.", ["attribute_id int", "product_id int", "attr_name text", "attr_value text"], ["product_id->products"]),
    ("product_tags", "Search tags attached to products.", ["product_id int", "tag text"], ["product_id->products"]),
    ("category_managers", "Employee responsible for each product category.", ["category_id int", "employee_id int"], ["category_id->categories", "employee_id->employees"]),
    ("search_queries", "Search terms customers typed in the store search box.", ["query_id int", "customer_id int", "query_text text", "results_count int", "searched_at timestamp"], ["customer_id->customers"]),
    ("product_recommendations", "Recommended related products shown on product pages.", ["product_id int", "recommended_product_id int", "score numeric"], ["product_id->products", "recommended_product_id->products"]),
    ("fraud_flags", "Orders flagged by the fraud detection system.", ["flag_id int", "order_id int", "risk_score numeric", "flagged_at timestamp", "resolved boolean"], ["order_id->orders"]),
    ("audit_log", "Audit trail of administrative actions.", ["log_id int", "employee_id int", "action text", "entity text", "logged_at timestamp"], ["employee_id->employees"]),
    ("store_locations", "Physical retail stores / pickup points.", ["store_id int", "name text", "city text", "state text", "opened_on date"], []),
    ("store_pickups", "Orders picked up in a physical store instead of shipped.", ["pickup_id int", "order_id int", "store_id int", "picked_up_at timestamp"], ["order_id->orders", "store_id->store_locations"]),
    ("affiliates", "Affiliate partners who refer traffic.", ["affiliate_id int", "name text", "commission_pct numeric"], []),
    ("affiliate_orders", "Orders attributed to an affiliate partner.", ["affiliate_id int", "order_id int"], ["affiliate_id->affiliates", "order_id->orders"]),
    ("supplier_certifications", "Quality / compliance certificates held by suppliers.", ["cert_id int", "supplier_id int", "certificate text", "valid_until date"], ["supplier_id->suppliers"]),
    ("supplier_ratings_history", "History of supplier quality ratings.", ["id int", "supplier_id int", "rating numeric", "rated_on date"], ["supplier_id->suppliers"]),
    ("quality_inspections", "Quality inspections of received products.", ["inspection_id int", "product_id int", "supplier_id int", "passed boolean", "inspected_on date"], ["product_id->products", "supplier_id->suppliers"]),
    ("returns_inspections", "Inspection outcome of returned items (restock or scrap).", ["inspection_id int", "return_id int", "outcome text", "inspected_on date"], ["return_id->returns"]),
]

DEPARTMENTS = ["legal", "facilities", "it_assets", "procurement_admin", "compliance", "content", "events",
               "partnerships", "forecasting", "budgeting", "recruiting", "internal_comms", "security",
               "sustainability", "brand", "pr", "research", "data_platform", "localization", "accessibility",
               "investor_relations", "insurance", "fleet", "real_estate", "office_supplies", "travel",
               "translations", "design_system", "qa_testing", "release_mgmt", "vendor_risk"]
ENTITIES = [("requests", "Requests raised to the {d} team."), ("records", "Master records maintained by {d}."),
            ("events", "Event log of the {d} function."), ("documents", "Documents stored by {d}."),
            ("approvals", "Approval workflow items for {d}.")]


def _table(name, comment, cols, fks) -> Table:
    columns = []
    for i, c in enumerate(cols):
        cname, ctype = c.split()
        columns.append(Column(cname, ctype, comment=None, is_pk=(i == 0 and cname.endswith("_id"))))
    fk_objs = []
    for f in fks:
        col, ref = f.split("->")
        fk_objs.append(ForeignKey(name, col, ref, "id"))
    return Table(name, columns, comment, fk_objs)


def _generated(rng: random.Random) -> list[Table]:
    out = []
    for d in DEPARTMENTS:
        root = f"{d}_records"
        for ent, comment in ENTITIES:
            name = f"{d}_{ent}"
            cols = [f"{ent[:-1]}_id int", "title text", "status text", "created_on date", "owner_employee_id int"]
            fks = ["owner_employee_id->employees"] if rng.random() < 0.5 else []
            if name != root:
                cols.append("record_id int")
                fks.append(f"record_id->{root}")
            out.append(_table(name, comment.format(d=d.replace("_", " ")), cols, fks))
    return out


def distractor_tables(seed: int = 7) -> list[Table]:
    rng = random.Random(seed)
    hand = [_table(*t) for t in HARD_NEGATIVES]
    gen = _generated(rng)
    rng.shuffle(gen)
    return hand + gen


def scaled_schema(base: Schema, total_tables: int, seed: int = 7) -> Schema:
    """Base schema + distractors up to `total_tables` tables (hard negatives first)."""
    extra = distractor_tables(seed)[: max(0, total_tables - len(base.tables))]
    # point FK ref columns at the real PK names of base tables
    pk = {t.name: next((c.name for c in t.columns if c.is_pk), "id") for t in base.tables.values()}
    for t in extra:
        pk.setdefault(t.name, t.columns[0].name)
    for t in extra:
        for fk in t.foreign_keys:
            fk.ref_column = pk.get(fk.ref_table, "id")
    return base.merged(Schema({t.name: t for t in extra}))
