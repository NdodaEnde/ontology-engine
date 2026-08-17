# Pharmacy Extract Specification

**Progno Labs** · v1.0 · August 2026
Issued on signature. Client obligation 1 in the pilot annex.

---

## What this is

Seven CSV files, dropped on a schedule into a directory we agree. They are read,
never written to. No system of yours is modified by this pilot.

**Send them in the order below.** Stock rows reference a site, a SKU and a batch;
a reference that cannot be resolved is rejected rather than silently attached to
nothing, so the master files must arrive with or before the transactional ones.

**Nothing here is patient-identifying.** Dispensing is supplied aggregated to
site and day. We do not request, and will not accept, patient names, file
numbers, ID numbers or any other identifier.

## Format

- UTF-8 CSV, comma-separated, one header row, column names exactly as below.
- Dates `YYYY-MM-DD`. Timestamps `YYYY-MM-DD` or ISO 8601.
- Empty cells are permitted for any column not marked **required**.
- Column names can be changed to match your export — tell us what they are and
  we map them once at binding. The names below are simply the default.

## The two timestamps, and why both are needed

Two columns appear on the transactional feeds and are easy to conflate:

| Column | Means |
|---|---|
| `AsAtDate` / `IssueDate` | when the world was in this state — the stock count date, the date the item was issued |
| `ExtractedAt` | when the file was produced |

We need both because the analysis reconstructs what was knowable **at the time**.
If a stock count from the 1st is only exported on the 15th, we could not have
acted on it before the 15th, and a report that pretends otherwise overstates what
the platform would have caught — and therefore overstates what we should commit
to. Setting `ExtractedAt` to the file's generation timestamp on every row is
correct and sufficient.

---

## 1. `sites.csv` — master

| Column | Required | Notes |
|---|---|---|
| `SiteCode` | ✅ | Unique. Referenced by every other file. |
| `SiteName` | | |
| `SiteType` | | pharmacy / theatre_store / ward / depot |
| `ColdChainCapable` | | `true` / `false`. **Governs whether cold-chain items may be routed to this site.** |
| `TransferLeadDays` | | Typical days to move stock to this site. |

## 2. `skus.csv` — master

| Column | Required | Notes |
|---|---|---|
| `SKUCode` | ✅ | Unique. |
| `Description` | | |
| `Category` | | |
| `PackSize` | | |
| `UnitValue` | | Rand per unit. **Without it, no rand value can be put on anything** — the write-off metric becomes a count. |
| `ShelfLifeDays` | | |
| `ColdChain` | | `true` / `false`. |
| `NappiCode` | | If held. Validated by the healthcare pack where present. |

## 3. `suppliers.csv` — master

| Column | Required | Notes |
|---|---|---|
| `SupplierCode` | ✅ | |
| `SupplierName` | | Used in reorder recommendations. |
| `LeadTimeDays` | | |
| `OTIFRate` | | On-time-in-full, if tracked. |

## 4. `batches.csv`

| Column | Required | Notes |
|---|---|---|
| `BatchNo` | ✅ | |
| `SKUCode` | ✅ | Must exist in `skus.csv`. |
| `ExpiryDate` | | **The single most consequential column in this specification** — see below. |
| `RecallStatus` | | `none` / `recalled`. Recalled batches are excluded from recommendations. |

> **`ExpiryDate` is a gate criterion.** Expiry-risk alerts and the expiry
> write-off metric are computed from it, and there is no substitute. A pilot site
> whose system cannot produce batch-level expiry dates has that scope adjusted at
> the gate and recorded in the capability profile — before baseline, not after.

## 5. `stock_on_hand.csv` — a running snapshot

| Column | Required | Notes |
|---|---|---|
| `SiteCode` | ✅ | Must exist in `sites.csv`. |
| `SKUCode` | ✅ | Must exist in `skus.csv`. |
| `BatchNo` | ✅ | Must exist in `batches.csv`. |
| `QuantityOnHand` | ✅ | |
| `Status` | | `available` / `reserved` / `quarantined`. Only `available` stock is recommended for movement. |
| `AsAtDate` | ✅ | Effective time. |
| `ExtractedAt` | ✅ | Entry time. |

> **This must be a snapshot of what is on the shelf, not a log of movements.**
> Each file states current quantity per site/SKU/batch; a batch that has left the
> shelf simply does not appear. If the file only lists receipts, on-hand
> accumulates forever, every site appears permanently full, and the platform
> concludes that no expiring stock can be moved anywhere — failing quietly, while
> still producing an answer. If your system can only export movements, tell us at
> binding and we will reconstruct on-hand from receipts less issues, and say so
> in the validation report.

## 6. `dispensing.csv` — aggregated

| Column | Required | Notes |
|---|---|---|
| `SiteCode` | ✅ | |
| `SKUCode` | ✅ | |
| `QuantityIssued` | ✅ | Total for that site, SKU and day. |
| `IssueDate` | ✅ | Effective time. |
| `ExtractedAt` | ✅ | Entry time. |

Aggregated to site and day. No patient-level rows.

This file is what makes a receiving site's appetite measurable: a transfer is
only recommended where the destination actually consumes the item fast enough to
use it before expiry. Without dispensing, that judgement cannot be made and
expiry alerts cannot be raised.

## 7. `purchase_orders.csv`

| Column | Required | Notes |
|---|---|---|
| `PONumber` | ✅ | |
| `SupplierCode` | | |
| `SKUCode` | | |
| `SiteCode` | | |
| `PromisedDate` | | |
| `Quantity`, `Price`, `Status`, `TenderRef` | | |

---

## History for the baseline

Separately from the recurring extract, the baseline needs **12 months of history**
(client obligation 4): write-off records and buy-out records per pilot site, with
site, SKU, batch, quantity, rand value and date. Same format rules. This is what
the replay analysis runs against, and therefore what the committed outcome range
is grounded in.

## What happens next

At binding we run every file through the platform, resolve every reference, and
return a **validation report**: what loaded, what was rejected and precisely why,
with examples — plus a generated capability profile stating which alert classes
your data supports, and for each one it does not, the specific change that would
enable it.

Nothing is written during that check, and no result is assumed. If something in
here cannot be produced, that is a normal finding and we would rather have it in
week one than in month three.
