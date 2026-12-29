-- Каталог: стенд → колекція → артикул.
-- Продажі й резерви отримують необовʼязковий article_id.
-- Історичні рядки лишаються без артикула.

CREATE TABLE IF NOT EXISTS collections (
    id BIGSERIAL PRIMARY KEY,
    stand_id BIGINT REFERENCES stands(id),
    brand_id BIGINT NOT NULL REFERENCES brands(id),
    name VARCHAR(150) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INT NOT NULL DEFAULT 0,
    CONSTRAINT uq_collection_brand UNIQUE (brand_id)
);

CREATE INDEX IF NOT EXISTS idx_collections_stand ON collections(stand_id);
CREATE INDEX IF NOT EXISTS idx_collections_brand ON collections(brand_id);

CREATE TABLE IF NOT EXISTS articles (
    id BIGSERIAL PRIMARY KEY,
    collection_id BIGINT NOT NULL REFERENCES collections(id),
    code VARCHAR(120) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order INT NOT NULL DEFAULT 0,
    CONSTRAINT uq_article_collection_code UNIQUE (collection_id, code)
);

CREATE INDEX IF NOT EXISTS idx_articles_collection ON articles(collection_id);

ALTER TABLE sales ADD COLUMN IF NOT EXISTS article_id BIGINT REFERENCES articles(id);
CREATE INDEX IF NOT EXISTS idx_sales_article ON sales(article_id);

ALTER TABLE reserves ADD COLUMN IF NOT EXISTS article_id BIGINT REFERENCES articles(id);
CREATE INDEX IF NOT EXISTS idx_reserves_article ON reserves(article_id);
