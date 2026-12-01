-- The tables sqlc generates its queries from.
CREATE TABLE items (
  id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  price_cents BIGINT NOT NULL
);

CREATE TABLE orders (
  id BIGSERIAL PRIMARY KEY,
  item_id BIGINT NOT NULL REFERENCES items (id),
  expires_at TIMESTAMPTZ NOT NULL
);
