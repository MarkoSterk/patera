CREATE TABLE products (id serial PRIMARY KEY, sku text NOT NULL, name text NOT NULL, price int NOT NULL);
CREATE TABLE authors (id serial PRIMARY KEY, name text NOT NULL);
CREATE TABLE posts (
    id serial PRIMARY KEY,
    author_id int NOT NULL REFERENCES authors,
    title text NOT NULL,
    body text NOT NULL,
    views int NOT NULL
);
CREATE TABLE comments (
    id serial PRIMARY KEY,
    post_id int NOT NULL REFERENCES posts,
    name text NOT NULL,
    text text NOT NULL
);
CREATE TABLE orders (id serial PRIMARY KEY, customer text NOT NULL, total int NOT NULL);
CREATE TABLE order_lines (
    id serial PRIMARY KEY,
    order_id int NOT NULL REFERENCES orders,
    product_id int NOT NULL REFERENCES products,
    quantity int NOT NULL,
    price int NOT NULL
);

INSERT INTO products (sku, name, price)
SELECT 'SKU-' || i, 'Product ' || i, 100 + i * 7 % 5000 FROM generate_series(1, 1000) i;
INSERT INTO authors (name) SELECT 'Author ' || i FROM generate_series(1, 100) i;
INSERT INTO posts (author_id, title, body, views)
SELECT 1 + i % 100, 'Post ' || i, repeat('Lorem ipsum dolor sit amet. ', 20), (i * 7919) % 1000
FROM generate_series(1, 10000) i;
INSERT INTO comments (post_id, name, text)
SELECT 1 + i % 10000, 'Reader ' || i % 500, 'Comment number ' || i FROM generate_series(1, 100000) i;

CREATE INDEX ON posts (views DESC, id);
CREATE INDEX ON posts (author_id);
CREATE INDEX ON comments (post_id);
CREATE INDEX ON order_lines (order_id);
VACUUM ANALYZE;
