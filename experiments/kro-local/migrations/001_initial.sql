CREATE TABLE IF NOT EXISTS products (
    slug text PRIMARY KEY,
    category smallint NOT NULL CHECK (category >= 0),
    position smallint NOT NULL UNIQUE,
    name text NOT NULL,
    price_cents integer NOT NULL CHECK (price_cents > 0),
    presentation jsonb NOT NULL
);

CREATE TABLE IF NOT EXISTS option_groups (
    code text PRIMARY KEY,
    label text NOT NULL,
    multiple boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS option_choices (
    group_code text NOT NULL REFERENCES option_groups(code),
    choice_number smallint NOT NULL CHECK (choice_number >= 0),
    label text NOT NULL,
    surcharge_cents integer NOT NULL CHECK (surcharge_cents >= 0),
    PRIMARY KEY (group_code, choice_number)
);

CREATE TABLE IF NOT EXISTS product_option_groups (
    product_slug text NOT NULL REFERENCES products(slug),
    group_code text NOT NULL REFERENCES option_groups(code),
    position smallint NOT NULL,
    PRIMARY KEY (product_slug, group_code)
);

CREATE TABLE IF NOT EXISTS branches (
    code text PRIMARY KEY,
    name text NOT NULL,
    position smallint NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS branch_stock (
    branch_code text NOT NULL REFERENCES branches(code),
    product_slug text NOT NULL REFERENCES products(slug),
    quantity integer NOT NULL CHECK (quantity >= 0),
    PRIMARY KEY (branch_code, product_slug)
);

CREATE TABLE IF NOT EXISTS pickup_orders (
    order_id uuid PRIMARY KEY,
    request_hash text NOT NULL CHECK (length(request_hash) = 64),
    branch_code text NOT NULL REFERENCES branches(code),
    pickup_at timestamptz NOT NULL,
    total_cents bigint NOT NULL CHECK (total_cents >= 0),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS order_items (
    order_id uuid NOT NULL REFERENCES pickup_orders(order_id),
    line_number smallint NOT NULL,
    product_slug text NOT NULL REFERENCES products(slug),
    product_name text NOT NULL,
    quantity smallint NOT NULL CHECK (quantity BETWEEN 1 AND 12),
    unit_price_cents integer NOT NULL CHECK (unit_price_cents > 0),
    PRIMARY KEY (order_id, line_number)
);

CREATE TABLE IF NOT EXISTS order_item_options (
    order_id uuid NOT NULL,
    line_number smallint NOT NULL,
    group_code text NOT NULL,
    choice_number smallint NOT NULL,
    choice_label text NOT NULL,
    surcharge_cents integer NOT NULL CHECK (surcharge_cents >= 0),
    PRIMARY KEY (order_id, line_number, group_code, choice_number),
    FOREIGN KEY (order_id, line_number) REFERENCES order_items(order_id, line_number),
    FOREIGN KEY (group_code, choice_number) REFERENCES option_choices(group_code, choice_number)
);
