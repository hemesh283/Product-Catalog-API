-- Indexing lab: measures how an index on category_id changes query plans.
--
-- Run it from the project root while the stack is up:
--   docker compose exec -T db psql -U catalog -d catalog < scripts/indexing_lab.sql
--
-- It builds a throwaway table (products_lab) with 200,000 rows, measures two
-- queries without an index, adds the index, measures again, then drops the
-- table. The real products table is never changed.

\pset pager off
\set ON_ERROR_STOP on

\echo
\echo '== 1. Build products_lab: same columns and rules as products, 200,000 rows =='
DROP TABLE IF EXISTS products_lab;

-- INCLUDING ALL would also copy the indexes of products, including
-- idx_products_category_id from migration 004, and the "before" numbers would
-- already have an index. So copy everything except indexes.
CREATE TABLE products_lab (
    LIKE products INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING IDENTITY
);

-- Category 1: rows 1-60,000 (30% of the table, stored together on disk).
-- Categories 2-101: the other 140,000 rows, about 1,400 each (0.7%), spread out.
INSERT INTO products_lab (name, category_id, description, price_paise, stock, image_url)
SELECT
    'Lab product ' || n,
    CASE WHEN n <= 60000 THEN 1 ELSE 2 + (n % 100) END,
    'Generated for the indexing experiment.',
    (random() * 1000000)::int,
    (random() * 100)::int,
    '/images/keyboard.webp'
FROM generate_series(1, 200000) AS n;

-- Give the planner fresh statistics about the new data.
ANALYZE products_lab;

SELECT count(*) AS rows,
       pg_size_pretty(pg_relation_size('products_lab')) AS table_size
FROM products_lab;

\echo
\echo '== 2. BEFORE the index: rare category 5 (0.7% of rows) =='
EXPLAIN ANALYZE SELECT * FROM products_lab WHERE category_id = 5;

\echo
\echo '== 3. BEFORE the index: popular category 1 (30% of rows) =='
EXPLAIN ANALYZE SELECT * FROM products_lab WHERE category_id = 1;

\echo
\echo '== 4. Create the index on category_id =='
CREATE INDEX idx_products_lab_category_id ON products_lab (category_id);
ANALYZE products_lab;

SELECT pg_size_pretty(pg_relation_size('idx_products_lab_category_id')) AS index_size;

\echo
\echo '== 5. AFTER the index: rare category 5 =='
EXPLAIN ANALYZE SELECT * FROM products_lab WHERE category_id = 5;

\echo
\echo '== 6. AFTER the index: popular category 1 =='
EXPLAIN ANALYZE SELECT * FROM products_lab WHERE category_id = 1;

\echo
\echo '== 7. The real products table (about 10 rows): the planner skips the index =='
EXPLAIN ANALYZE SELECT * FROM products WHERE deleted_at IS NULL AND category_id = 1;

\echo
\echo '== 8. Clean up: drop the lab table =='
DROP TABLE products_lab;