-- ============================================================================
-- DEMO PACK — registry seeds (action_type definitions)
-- ----------------------------------------------------------------------------
-- Declarative: each row maps an action api_name to a registered pack function,
-- its JSON Schema (which is ALSO the LLM tool schema), and its governance
-- posture (requires_approval + approver_role). Idempotent via ON CONFLICT,
-- mirroring the pack-load upsert.
-- ============================================================================

INSERT INTO action_type
    (api_name, applies_to_type, params_schema, function_ref, requires_approval, approver_role, side_effect)
VALUES
    ('create_po', NULL,
     '{"type":"object","required":["po_number"],
       "properties":{"po_number":{"type":"string"},"total_amount":{"type":"number"}},
       "additionalProperties":false}',
     'create_po', false, NULL, 'Creates a purchase order'),

    ('set_po_status', NULL,
     '{"type":"object","required":["po_id","new_status"],
       "properties":{"po_id":{"type":"string"},
                     "new_status":{"enum":["open","reconciled","cancelled"]}},
       "additionalProperties":false}',
     'set_po_status', true, 'approver', 'Changes a purchase order status'),

    ('reconcile_delivery_vs_po', NULL,
     '{"type":"object","required":["po_id","delivery_id"],
       "properties":{"po_id":{"type":"string"},"delivery_id":{"type":"string"}},
       "additionalProperties":false}',
     'reconcile_delivery_vs_po', true, 'approver', 'Reconciles a delivery against a PO'),

    ('touch_two', NULL,
     '{"type":"object","required":["first_id","second_id"],
       "properties":{"first_id":{"type":"string"},"second_id":{"type":"string"}},
       "additionalProperties":false}',
     'touch_two', false, NULL, 'Test: bumps two POs'),

    ('fail_after_mutate', NULL,
     '{"type":"object","required":["po_id"],
       "properties":{"po_id":{"type":"string"}},"additionalProperties":false}',
     'fail_after_mutate', false, NULL, 'Test: mutates then fails')
-- Every declared column is restated on conflict: a pack is DECLARATIVE, so
-- re-running it must converge the row to what the pack says, never leave a
-- previously-set column (e.g. proposer_role) lingering from an earlier state.
ON CONFLICT (api_name) DO UPDATE SET
    params_schema     = EXCLUDED.params_schema,
    function_ref      = EXCLUDED.function_ref,
    requires_approval = EXCLUDED.requires_approval,
    approver_role     = EXCLUDED.approver_role,
    proposer_role     = EXCLUDED.proposer_role,
    side_effect       = EXCLUDED.side_effect;
