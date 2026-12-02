-- Smart Database Assistant: e-commerce schema (15 tables).
-- Several "connector" tables (order_items, product_suppliers, inventory, returns)
-- carry little business meaning on their own but are required for multi-hop joins.
-- These are exactly the tables plain top-k semantic retrieval tends to miss.

DROP SCHEMA IF EXISTS public CASCADE;
CREATE SCHEMA public;

CREATE TABLE categories (
    category_id        SERIAL PRIMARY KEY,
    name               TEXT NOT NULL,
    parent_category_id INT REFERENCES categories(category_id)
);
COMMENT ON TABLE categories IS 'Product categories; top-level categories have no parent.';

CREATE TABLE suppliers (
    supplier_id   SERIAL PRIMARY KEY,
    company_name  TEXT NOT NULL,
    country       TEXT NOT NULL,
    contact_email TEXT,
    rating        NUMERIC(2,1)
);
COMMENT ON TABLE suppliers IS 'Vendors / manufacturers that supply products to the store.';
COMMENT ON COLUMN suppliers.rating IS 'Internal supplier quality rating from 1.0 to 5.0.';

CREATE TABLE products (
    product_id    SERIAL PRIMARY KEY,
    name          TEXT NOT NULL,
    category_id   INT NOT NULL REFERENCES categories(category_id),
    list_price    NUMERIC(10,2) NOT NULL,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    launched_on   DATE NOT NULL
);
COMMENT ON TABLE products IS 'Items sold in the store (catalog). There is no cost / margin information.';
COMMENT ON COLUMN products.list_price IS 'Current catalog price in USD (actual sale price is order_items.unit_price).';

CREATE TABLE product_suppliers (
    product_id     INT NOT NULL REFERENCES products(product_id),
    supplier_id    INT NOT NULL REFERENCES suppliers(supplier_id),
    is_primary     BOOLEAN NOT NULL,
    lead_time_days INT NOT NULL,
    PRIMARY KEY (product_id, supplier_id)
);
COMMENT ON TABLE product_suppliers IS 'Which suppliers provide which products (many-to-many link).';

CREATE TABLE customers (
    customer_id SERIAL PRIMARY KEY,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    email       TEXT NOT NULL,
    city        TEXT NOT NULL,
    state       TEXT NOT NULL,
    country     TEXT NOT NULL,
    segment     TEXT NOT NULL,
    signup_date DATE NOT NULL
);
COMMENT ON TABLE customers IS 'People and businesses who buy from the store.';
COMMENT ON COLUMN customers.state IS 'Full US state name, e.g. California.';
COMMENT ON COLUMN customers.segment IS 'Customer segment: Consumer, Corporate or Small Business.';

CREATE TABLE employees (
    employee_id SERIAL PRIMARY KEY,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    title       TEXT NOT NULL,
    department  TEXT NOT NULL,
    region      TEXT NOT NULL,
    manager_id  INT REFERENCES employees(employee_id),
    hire_date   DATE NOT NULL
);
COMMENT ON TABLE employees IS 'Staff, including the sales representatives assigned to orders.';
COMMENT ON COLUMN employees.region IS 'Sales region: West, Midwest, South or Northeast.';

CREATE TABLE coupons (
    coupon_id    SERIAL PRIMARY KEY,
    code         TEXT NOT NULL UNIQUE,
    discount_pct NUMERIC(4,1) NOT NULL,
    valid_from   DATE NOT NULL,
    valid_to     DATE NOT NULL
);
COMMENT ON TABLE coupons IS 'Promotional discount codes that can be applied to an order.';

CREATE TABLE orders (
    order_id     SERIAL PRIMARY KEY,
    customer_id  INT NOT NULL REFERENCES customers(customer_id),
    employee_id  INT REFERENCES employees(employee_id),
    coupon_id    INT REFERENCES coupons(coupon_id),
    order_date   DATE NOT NULL,
    status       TEXT NOT NULL,
    channel      TEXT NOT NULL
);
COMMENT ON TABLE orders IS 'Customer purchases (order header). Line items are in order_items.';
COMMENT ON COLUMN orders.status IS 'pending, shipped, delivered or cancelled. Cancelled orders are excluded from revenue.';
COMMENT ON COLUMN orders.channel IS 'Sales channel: web, mobile or phone.';
COMMENT ON COLUMN orders.employee_id IS 'Sales representative responsible for the order.';

CREATE TABLE order_items (
    order_item_id SERIAL PRIMARY KEY,
    order_id      INT NOT NULL REFERENCES orders(order_id),
    product_id    INT NOT NULL REFERENCES products(product_id),
    quantity      INT NOT NULL,
    unit_price    NUMERIC(10,2) NOT NULL,
    discount      NUMERIC(4,3) NOT NULL DEFAULT 0
);
COMMENT ON TABLE order_items IS 'Line items of each order. Revenue of a line = quantity * unit_price * (1 - discount).';
COMMENT ON COLUMN order_items.discount IS 'Fractional discount on the line, 0.10 = 10% off.';

CREATE TABLE payments (
    payment_id   SERIAL PRIMARY KEY,
    order_id     INT NOT NULL REFERENCES orders(order_id),
    method       TEXT NOT NULL,
    amount       NUMERIC(10,2) NOT NULL,
    paid_at      TIMESTAMP NOT NULL,
    status       TEXT NOT NULL
);
COMMENT ON TABLE payments IS 'Payment transactions for orders.';
COMMENT ON COLUMN payments.method IS 'credit_card, paypal, gift_card or bank_transfer.';
COMMENT ON COLUMN payments.status IS 'completed, failed or refunded.';

CREATE TABLE reviews (
    review_id   SERIAL PRIMARY KEY,
    product_id  INT NOT NULL REFERENCES products(product_id),
    customer_id INT NOT NULL REFERENCES customers(customer_id),
    rating      INT NOT NULL CHECK (rating BETWEEN 1 AND 5),
    review_text TEXT,
    created_at  DATE NOT NULL
);
COMMENT ON TABLE reviews IS 'Product ratings (1-5 stars) written by customers.';

CREATE TABLE warehouses (
    warehouse_id SERIAL PRIMARY KEY,
    name         TEXT NOT NULL,
    city         TEXT NOT NULL,
    state        TEXT NOT NULL
);
COMMENT ON TABLE warehouses IS 'Fulfilment centres that hold stock and ship orders.';

CREATE TABLE inventory (
    warehouse_id      INT NOT NULL REFERENCES warehouses(warehouse_id),
    product_id        INT NOT NULL REFERENCES products(product_id),
    quantity_on_hand  INT NOT NULL,
    reorder_level     INT NOT NULL,
    PRIMARY KEY (warehouse_id, product_id)
);
COMMENT ON TABLE inventory IS 'Current stock level of each product in each warehouse.';

CREATE TABLE shipments (
    shipment_id  SERIAL PRIMARY KEY,
    order_id     INT NOT NULL REFERENCES orders(order_id),
    warehouse_id INT NOT NULL REFERENCES warehouses(warehouse_id),
    carrier      TEXT NOT NULL,
    shipped_at   DATE NOT NULL,
    delivered_at DATE
);
COMMENT ON TABLE shipments IS 'Shipping / delivery records of orders. delivered_at is NULL while in transit.';

CREATE TABLE returns (
    return_id     SERIAL PRIMARY KEY,
    order_item_id INT NOT NULL REFERENCES order_items(order_item_id),
    reason        TEXT NOT NULL,
    refund_amount NUMERIC(10,2) NOT NULL,
    returned_at   DATE NOT NULL
);
COMMENT ON TABLE returns IS 'Returned line items and the refund issued.';
COMMENT ON COLUMN returns.reason IS 'damaged, wrong_item, not_as_described, changed_mind or late_delivery.';
