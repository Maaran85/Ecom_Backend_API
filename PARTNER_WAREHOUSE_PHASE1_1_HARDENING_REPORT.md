# PARTNER WAREHOUSE MANAGEMENT — PHASE 1.1 HARDENING REPORT

**Repository:** `Ecom_Backend_API`  
**Execution Date:** 2026-11-16  
**Mode:** Implementation — Backend Only  
**Status:** COMPLETED & VERIFIED (22/22 partner warehouse tests passed + 11/11 regression tests passed)

---

## Executive Summary

Phase 1.1 Security and Business Rule Hardening of **MuliKart Partner Warehouse Management** has been fully completed strictly within `Ecom_Backend_API`. No modifications were made to `Ecom_Frontend_App`.

This phase hardens three critical areas identified in the Phase 1 Final Security Review:
1. **Primary Warehouse Deactivation:** Eliminated unexpected primary reassignment by strictly enforcing that when multiple active warehouses remain, an explicit and valid `replacement_primary_hub_id` must be supplied. Automatic promotion is now strictly confined to the scenario where exactly one other active warehouse remains.
2. **Administrative Authorization Scoping:** Ordinary `ADMIN` and `ADMIN_USER` roles are strictly blocked from arbitrary cross-partner warehouse management; only `SUPER_ADMIN` retains multi-partner oversight (with an explicit `partner_id` parameter).
3. **Central Hub Authorization Audit & Safe Policy:** Audited Central hub infrastructure across the codebase and database, documented the missing granular partner-to-central-hub authorization mechanism, established safety invariants preserving partner isolation, and proposed the smallest safe database-backed solution.

---

## 1. Modified Files

1. **`routers/partner_warehouses.py`**
   - **Administrative Scoping:** Replaced `require_partner_or_admin` dependency on all warehouse management endpoints with `require_partner_or_super_admin`.
   - **Role Restriction:** Updated `resolve_effective_partner_id` and `require_partner_or_super_admin` to strictly restrict cross-partner management to `SUPER_ADMIN`. Blocked ordinary `ADMIN` and `ADMIN_USER` unless explicitly bound to a partner via `current_user.partner_id`.
   - **Deactivation Rules:** Updated `DELETE /api/v1/partner/warehouses/{hub_id}`:
     - If `len(other_active_hubs) == 1`: Allows automatic promotion of the single remaining active warehouse (or explicit replacement if specified).
     - If `len(other_active_hubs) > 1`: Strictly requires valid `replacement_primary_hub_id`. Returns `400 Bad Request` if omitted or invalid.
     - If `len(other_active_hubs) == 0`: Deactivates sole warehouse and clears `is_primary = False`.
     - **Transactional Invariant:** Sets `warehouse.is_primary = False`, `warehouse.is_active = False` and executes `await db.flush()` before promoting the replacement warehouse, preventing transient duplicate key violations against the PostgreSQL partial unique index `uq_partner_active_primary_hub`.
2. **`tests/test_partner_warehouse_management.py`**
   - Expanded `test_12_primary_warehouse_deactivation_follows_replacement_rules` to test sole warehouse deactivation, multiple remaining warehouses requiring explicit replacement, invalid replacement rejection, and single remaining warehouse auto-promotion.
   - Added `test_18b_regular_admin_and_admin_user_restricted` asserting that ordinary `ADMIN` and `ADMIN_USER` are rejected with `403 Forbidden`.
   - Added `test_21_central_hub_and_partner_isolation` asserting that platform Central hubs cannot be managed, updated, or made primary by Partner users.

---

## 2. Exact Authorization Rules Implemented

### A. Partner Warehouse Management Operations (`/api/v1/partner/warehouses`)

| Role | Access Level | Scoping Rule |
|---|---|---|
| **Partner Staff** (`PARTNER_CATALOG_MANAGER`, `PARTNER_BACKOFFICE`, etc.) | Full CRUD on own warehouses | Strictly scoped to `current_user.partner_id`. Client-supplied `partner_id` parameter is ignored. |
| **Super Admin** (`UserRole.SUPER_ADMIN`) | Full CRUD across any Partner | Must explicitly provide `partner_id` query parameter (or fall back to `current_user.partner_id`). |
| **Ordinary Admin** (`UserRole.ADMIN`, `UserRole.ADMIN_USER`) | **Blocked** (HTTP 403 Forbidden) | Cannot manage partner warehouses across arbitrary partners. Only allowed if account has a legitimate partner affiliation (`current_user.partner_id IS NOT NULL`). |
| **Dealers / Hub Staff / Customers** | **Blocked** (HTTP 403 Forbidden) | No access to `/api/v1/partner/warehouses`. |

### B. Unmodified Application Modules
The platform's global permissions in `core/permissions.py` (such as `require_admin`, `require_dealer`, `require_dealer_or_admin`, etc.) remain completely untouched. Admin authority over general catalog moderation, finance, and system configuration remains unchanged.

---

## 3. Primary Warehouse Deactivation: Exact Workflow & Decision Tree

When `DELETE /api/v1/partner/warehouses/{hub_id}` is invoked:

```
[Target Warehouse Found & Locked with FOR UPDATE]
                    │
   [Check Physical Stock == 0] ──(No)──> [HTTP 400 Bad Request]
                    │ (Yes)
   [Check Active/Published Auctions == 0] ──(No)──> [HTTP 400 Bad Request]
                    │ (Yes)
   [Check Pending Winner Settlements == 0] ──(No)──> [HTTP 400 Bad Request]
                    │ (Yes)
       [Was Target Hub Primary?]
             │               │
            (No)            (Yes)
             │               │
             │     [Query other active warehouses of this partner]
             │               │
             │     ┌─────────┴────────────────────────┐
             │     │                                  │
      (len == 0: Sole Wh)             (len == 1: Single Other Wh)
             │                                        │
     [Clear is_primary = False]        [Promote single remaining Wh]
             │                         (or explicit if specified)
             │                                        │
             │                        (len > 1: Multiple Other Wh)
             │                                        │
             │                         [Is replacement_id provided?]
             │                                   │          │
             │                                 (No)        (Yes)
             │                                   │          │
             │                            [HTTP 400]   [Validate belongs
             │                                          to partner & active]
             │                                                  │
             └───────────────────────┬──────────────────────────┘
                                     │
           [Demote target warehouse: is_primary=False, is_active=False]
           [Execute db.flush() to release partial unique constraint]
           [Promote replacement hub: is_primary=True]
           [Execute db.commit()]
```

---

## 4. Central Hub Authorization: Deep-Dive Audit & Policy

### 4.1 Investigation Findings
1. **Database Schema:** `delivery_hubs` contains `partner_id` (added in migration `p1a2b3c4d5e6`) and `dealer_id`. There is currently **no association table** (such as `partner_hub_authorizations` or `partner_central_hubs`) linking Partners to specific Central hubs.
2. **Current Database Content:** In PostgreSQL `onlineshopappdb`, all existing 36 active delivery hubs have either a `dealer_id` (dealer showrooms/warehouses) or a `partner_id` (partner warehouses). Currently, zero active delivery hubs have `dealer_id IS NULL AND partner_id IS NULL`.
3. **Current Code Logic:** In `routers/inventory.py`:
   - `GET /api/v1/inventory/partner/hubs` returns hubs where `DeliveryHub.partner_id == partner_id`, `Dealer.partner_id == partner_id`, or `(DeliveryHub.dealer_id.is_(None) AND DeliveryHub.partner_id.is_(None))`.
   - `POST /api/v1/inventory/partner/stock-in` checks if `hub.partner_id is not None and hub.partner_id != resolved_partner_id`, which allows a hub with `partner_id IS NULL AND dealer_id IS NULL` to accept stock.

### 4.2 Security Analysis & Risk
- **Risk:** If a Central hub is created by Super Admin with `dealer_id = NULL` and `partner_id = NULL`, any Partner could potentially stock in inventory to that Central hub without explicit administrative onboarding.
- **Partner Isolation Invariant:** Under no circumstances can a Partner manage, update, designate primary, or delete a Central Hub because all `/partner/warehouses` endpoints enforce `DeliveryHub.partner_id == effective_partner_id`. Central hubs (`partner_id IS NULL`) are completely unreachable via warehouse management.

### 4.3 Recommended Smallest Safe Solution (Proposal for Future Migration)
To enable granular, explicitly authorized access to Central Hubs without broad assumptions:
- **Association Table Proposal:**
  ```sql
  CREATE TABLE partner_authorized_central_hubs (
      id SERIAL PRIMARY KEY,
      partner_id INTEGER NOT NULL REFERENCES partners(id) ON DELETE CASCADE,
      hub_id INTEGER NOT NULL REFERENCES delivery_hubs(id) ON DELETE CASCADE,
      is_active BOOLEAN NOT NULL DEFAULT true,
      created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
      UNIQUE (partner_id, hub_id)
  );
  ```
- **Interim Hardening:** Until that migration is approved, Central hubs remain platform facilities that cannot be altered or claimed by any Partner.

---

## 5. Verification & Test Execution Results

### A. Partner Warehouse Management Test Suite (`tests/test_partner_warehouse_management.py`)
Executed against PostgreSQL with 22 comprehensive test cases:

```
collected 22 items

tests/test_partner_warehouse_management.py::test_01_partner_can_create_warehouse PASSED [  4%]
tests/test_partner_warehouse_management.py::test_02_first_warehouse_automatically_becomes_primary PASSED [  9%]
tests/test_partner_warehouse_management.py::test_03_second_warehouse_does_not_replace_primary PASSED [ 13%]
tests/test_partner_warehouse_management.py::test_04_partner_can_list_own_warehouses PASSED [ 18%]
tests/test_partner_warehouse_management.py::test_05_partner_cannot_view_another_partner_warehouse PASSED [ 22%]
tests/test_partner_warehouse_management.py::test_06_partner_cannot_update_another_partner_warehouse PASSED [ 27%]
tests/test_partner_warehouse_management.py::test_07_partner_cannot_deactivate_another_partner_warehouse PASSED [ 31%]
tests/test_partner_warehouse_management.py::test_08_partner_cannot_inject_another_partner_id PASSED [ 36%]
tests/test_partner_warehouse_management.py::test_09_partner_can_designate_primary_warehouse PASSED [ 40%]
tests/test_partner_warehouse_management.py::test_10_only_one_active_primary_warehouse_per_partner PASSED [ 45%]
tests/test_partner_warehouse_management.py::test_11_inactive_warehouse_cannot_become_primary PASSED [ 50%]
tests/test_partner_warehouse_management.py::test_12_primary_warehouse_deactivation_follows_replacement_rules PASSED [ 54%]
tests/test_partner_warehouse_management.py::test_13_warehouse_with_physical_stock_cannot_be_deactivated PASSED [ 59%]
tests/test_partner_warehouse_management.py::test_14_warehouse_with_active_auction_commitments_cannot_be_deactivated PASSED [ 63%]
tests/test_partner_warehouse_management.py::test_15_safe_soft_deletion_preserves_historical_records PASSED [ 68%]
tests/test_partner_warehouse_management.py::test_16_optional_coordinates_are_accepted PASSED [ 72%]
tests/test_partner_warehouse_management.py::test_17_invalid_pincode_is_rejected PASSED [ 77%]
tests/test_partner_warehouse_management.py::test_18_super_admin_administrative_access PASSED [ 81%]
tests/test_partner_warehouse_management.py::test_18b_regular_admin_and_admin_user_restricted PASSED [ 86%]
tests/test_partner_warehouse_management.py::test_19_dealer_warehouse_functionality_remains_unchanged PASSED [ 90%]
tests/test_partner_warehouse_management.py::test_20_existing_stock_in_functionality_remains_unchanged PASSED [ 95%]
tests/test_partner_warehouse_management.py::test_21_central_hub_and_partner_isolation PASSED [100%]

================= 22 passed, 81 warnings in 81.67s (0:01:21) ==================
```

### B. Existing Inventory & Type A Auction Regression Test Suite (`tests/test_partner_inventory_and_type_a_auction_stock.py`)
Executed to verify zero regressions across existing stock-in and auction ring-fencing operations:

```
collected 11 items

tests/test_partner_inventory_and_type_a_auction_stock.py::test_1_partner_adds_stock_to_authorized_hub PASSED [  9%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_2_partner_cannot_add_stock_to_another_partners_product PASSED [ 18%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_3_partner_cannot_add_stock_to_unauthorized_hub PASSED [ 27%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_4_dealer_cannot_modify_partner_stock PASSED [ 36%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_5_admin_authorized_stock_receipt_works PASSED [ 45%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_6_product_stock_is_visible_in_partner_auction_creation PASSED [ 54%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_7_insufficient_stock_blocks_auction_creation PASSED [ 63%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_8_concurrent_auctions_cannot_over_reserve_stock PASSED [ 72%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_9_cancelled_auction_releases_stock PASSED [ 81%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_10_winner_order_conversion_consumes_reserved_stock_once PASSED [ 90%]
tests/test_partner_inventory_and_type_a_auction_stock.py::test_11_authorized_hubs_endpoint_scopes_correctly PASSED [100%]

====================== 11 passed, 81 warnings in 50.84s =======================
```

### C. Frontend Verification
Confirmed via `git status` that no files in `Ecom_Frontend_App` were modified.

---

## 6. Summary of Hardened System Invariants

1. **At Most One Active Primary Warehouse per Partner:** Enforced at both application and PostgreSQL database level via partial unique index `uq_partner_active_primary_hub`.
2. **Deterministic Primary Lifecycle:** Deactivation never guesses or silently reassigns primary status when multiple options exist; it requires explicit operator choice.
3. **Strict Privilege Hierarchy:** Only `SUPER_ADMIN` can perform multi-tenant administrative oversight. `ADMIN` and `ADMIN_USER` cannot manage partner warehouses across organizations.
4. **Zero Disruption to Existing Auctions & Showrooms:** Showroom inventory, dealer warehouse management, and Type A / Type B auction workflows remain completely intact.
