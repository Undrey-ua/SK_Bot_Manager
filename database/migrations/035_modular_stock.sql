-- Залишки модульних покриттів (бот «Залишки»)
CREATE TABLE IF NOT EXISTS modular_stock_items (
    id SERIAL PRIMARY KEY,
    article_normalized VARCHAR(120) NOT NULL,
    article_display VARCHAR(120) NOT NULL,
    product_name VARCHAR(500) NOT NULL,
    stock_pcs NUMERIC(14, 3) NOT NULL DEFAULT 0,
    stock_sqm NUMERIC(14, 3) NOT NULL DEFAULT 0,
    reserve_pcs NUMERIC(14, 3) NOT NULL DEFAULT 0,
    reserve_sqm NUMERIC(14, 3) NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_modular_stock_article
    ON modular_stock_items (article_normalized);

CREATE TABLE IF NOT EXISTS modular_stock_meta (
    id INTEGER PRIMARY KEY,
    updated_at TIMESTAMPTZ,
    updated_by_id INTEGER REFERENCES users (id)
);

INSERT INTO modular_stock_meta (id) VALUES (1)
ON CONFLICT (id) DO NOTHING;