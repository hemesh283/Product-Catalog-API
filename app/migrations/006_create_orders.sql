CREATE TABLE order_statuses (
    code TEXT PRIMARY KEY
);

INSERT INTO order_statuses (code) VALUES
    ('pending'),
    ('confirmed'),
    ('shipped'),
    ('delivered'),
    ('cancelled');

CREATE TABLE orders (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users (id),
    status     TEXT NOT NULL DEFAULT 'pending' REFERENCES order_statuses (code),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_orders_user_id ON orders (user_id);

CREATE TABLE order_items (
    order_id         UUID NOT NULL REFERENCES orders (id),
    product_id       INTEGER NOT NULL REFERENCES products (id),
    product_name     VARCHAR(200) NOT NULL,
    unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise >= 0),
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (order_id, product_id)
);