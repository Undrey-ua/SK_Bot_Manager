-- Пороги категорій A/B для порівняльної аналітики та прапорець свотчів у брендів.

CREATE TABLE IF NOT EXISTS compare_client_category_rules (
    period_kind VARCHAR(20) NOT NULL,
    category CHAR(1) NOT NULL CHECK (category IN ('A', 'B')),
    min_quantity NUMERIC(12, 2) NOT NULL,
    max_quantity NUMERIC(12, 2),
    PRIMARY KEY (period_kind, category)
);

INSERT INTO compare_client_category_rules (period_kind, category, min_quantity, max_quantity) VALUES
    ('year', 'A', 500, NULL),
    ('year', 'B', 250, 499.99),
    ('halfyear', 'A', 250, 499.99),
    ('halfyear', 'B', 125, 249.99),
    ('quarter', 'A', 125, 249.99),
    ('quarter', 'B', 50, 124.99),
    ('month', 'A', 50, 124.99),
    ('month', 'B', 2, 49.99)
ON CONFLICT (period_kind, category) DO NOTHING;

ALTER TABLE brands
    ADD COLUMN IF NOT EXISTS for_swatch BOOLEAN NOT NULL DEFAULT TRUE;

COMMENT ON TABLE compare_client_category_rules IS 'Пороги обсягу продажів (кв. м) для категорій A/B за типом періоду порівняння';
COMMENT ON COLUMN brands.for_swatch IS 'Бренд доступний для вибору як свотч у картці клієнта';