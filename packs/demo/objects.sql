-- ============================================================================
-- DEMO PACK — object tables (hand-written stub)
-- ----------------------------------------------------------------------------
-- These two tables stand in for what the schema generator will eventually emit
-- from registry definitions. They are hand-written here only so the action
-- engine has real tables to lock and mutate against. The hand-verified shape
-- doubles as a golden target the generator must later reproduce.
-- ============================================================================

CREATE TABLE IF NOT EXISTS purchase_order (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    po_number    text UNIQUE NOT NULL,
    status       text NOT NULL DEFAULT 'open'      -- open | reconciled | cancelled
                     CHECK (status IN ('open','reconciled','cancelled')),
    total_amount numeric NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS delivery (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    po_id            uuid REFERENCES purchase_order(id),
    delivered_amount numeric NOT NULL DEFAULT 0,
    status           text NOT NULL DEFAULT 'pending'   -- pending | reconciled
                         CHECK (status IN ('pending','reconciled'))
);
