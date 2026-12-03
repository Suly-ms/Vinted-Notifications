-- Buyer protection fee and total price (price + fee), as returned by Vinted's catalogue.
ALTER TABLE items
    ADD COLUMN service_fee NUMERIC(12, 2),
    ADD COLUMN total_price NUMERIC(12, 2);

-- Per-search seller country filter (ISO codes). Empty = every country the user's Vinted shows.
ALTER TABLE queries
    ADD COLUMN seller_countries TEXT[] NOT NULL DEFAULT '{}';

-- The default notification shows the real cost. Custom templates are left untouched.
UPDATE parameters
SET value = E'💶 {price} + {fee} protection = {total} (+ shipping)\n🛍️ {brand}\n📏 {size}'
WHERE key = 'message_template'
  AND value = E'💶 {price}\n🛍️ {brand}\n📏 {size}';
