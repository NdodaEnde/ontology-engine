"""Demo pack domain functions — the action implementations.

Each follows the contract in ontology_engine.functions: declare lock_targets,
then apply() the mutation against already-locked rows, returning one Mutation
per affected object. apply() re-validates against current state and does NO
external I/O.
"""

from ontology_engine.errors import RevalidationError
from ontology_engine.functions import Mutation, register_function


@register_function("create_po")
class CreatePO:
    """Create action — nothing to lock; inserts a new purchase_order."""

    def lock_targets(self, params):
        return []

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        cur.execute(
            "INSERT INTO purchase_order (po_number, total_amount) VALUES (%s, %s) RETURNING *",
            (params["po_number"], params.get("total_amount", 0)),
        )
        row = cur.fetchone()
        return [Mutation("purchase_order", row["id"], before=None, after=dict(row))]


@register_function("set_po_status")
class SetPOStatus:
    """Single-row update with re-validation: a cancelled PO cannot be changed."""

    def lock_targets(self, params):
        return [("purchase_order", "id", params["po_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        before = locked[("purchase_order", params["po_id"])]
        if before is None:
            raise RevalidationError("purchase_order not found")
        if before["status"] == "cancelled":
            raise RevalidationError("cannot change a cancelled purchase_order")
        cur.execute(
            "UPDATE purchase_order SET status = %s WHERE id::text = %s RETURNING *",
            (params["new_status"], str(params["po_id"])),
        )
        after = cur.fetchone()
        return [Mutation("purchase_order", params["po_id"], dict(before), dict(after))]


@register_function("reconcile_delivery_vs_po")
class ReconcileDeliveryVsPO:
    """Multi-row action — locks a PO and a delivery, reconciles both. Produces
    two audit rows sharing one invocation_id."""

    def lock_targets(self, params):
        return [
            ("purchase_order", "id", params["po_id"]),
            ("delivery", "id", params["delivery_id"]),
        ]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        po = locked[("purchase_order", params["po_id"])]
        d = locked[("delivery", params["delivery_id"])]
        if po is None or d is None:
            raise RevalidationError("po or delivery not found")
        if po["status"] != "open":
            raise RevalidationError("purchase_order is not open")
        if d["status"] != "pending":
            raise RevalidationError("delivery is not pending")

        cur.execute(
            "UPDATE purchase_order SET status = 'reconciled' WHERE id::text = %s RETURNING *",
            (str(params["po_id"]),),
        )
        po_after = cur.fetchone()
        cur.execute(
            "UPDATE delivery SET status = 'reconciled' WHERE id::text = %s RETURNING *",
            (str(params["delivery_id"]),),
        )
        d_after = cur.fetchone()
        return [
            Mutation("purchase_order", params["po_id"], dict(po), dict(po_after)),
            Mutation("delivery", params["delivery_id"], dict(d), dict(d_after)),
        ]


@register_function("touch_two")
class TouchTwo:
    """Test fixture: locks two purchase_orders and bumps total_amount on each.
    Used to prove deterministic lock ordering prevents deadlocks when two
    callers pass the same rows in opposite order."""

    def lock_targets(self, params):
        return [
            ("purchase_order", "id", params["first_id"]),
            ("purchase_order", "id", params["second_id"]),
        ]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        muts = []
        for pk in (params["first_id"], params["second_id"]):
            before = locked[("purchase_order", pk)]
            cur.execute(
                "UPDATE purchase_order SET total_amount = total_amount + 1 "
                "WHERE id::text = %s RETURNING *",
                (str(pk),),
            )
            muts.append(Mutation("purchase_order", pk, dict(before), dict(cur.fetchone())))
        return muts


@register_function("fail_after_mutate")
class FailAfterMutate:
    """Test fixture: mutates a row then raises, to prove the mutation AND the
    (never-written) audit row roll back together."""

    def lock_targets(self, params):
        return [("purchase_order", "id", params["po_id"])]

    def apply(self, cur, locked, params, invocation_id=None, actor=None):
        cur.execute(
            "UPDATE purchase_order SET status = 'reconciled' WHERE id::text = %s",
            (str(params["po_id"]),),
        )
        raise RuntimeError("boom after mutate")
