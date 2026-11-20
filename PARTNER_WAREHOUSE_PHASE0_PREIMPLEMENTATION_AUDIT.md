# MuliKart Partner Warehouse Management — Phase 0 Pre-Implementation Audit Report

**Date:** 2026-11-15  
**Platform:** MuliKart Multi-Tenant E-Commerce Architecture  
**Scope:** Phase 0 Pre-Implementation Audit (Read-Only Verification; No Code, Schema, or Migration Changes)  
**Repositories:**
- Backend: `Ecom_Backend_API`
- Frontend: `Ecom_Frontend_App`

---

## 1. Executive Summary

This Phase 0 Pre-Implementation Audit rigorously audits the codebase, database schema, entity models, authorization services, and user interfaces across `Ecom_Backend_API` and `Ecom_Frontend_App` to establish the exact pre-implementation baseline for **Partner Warehouse Management**.

### Key Baseline Confirmations
1. **Model Reuse is Feasible and Clean:** `models/hub.py` (`delivery_hubs`) already contains `partner_id` (via migration `p1a2b3c4d5e6`). No secondary warehouse table is required. Setting `partner_id = <partner.id>` and `dealer_id = NULL` cleanly establishes Partner ownership.
2. **Missing Backend CRUD:** Currently, `delivery_hubs` CRUD exists only for Dealers (`POST /dealers/hubs`). There is **no REST API for Partner warehouse management**. We must create a dedicated `routers/partner_warehouses.py` (or extend `routers/partners.py`) providing CRUD scoped to `current_user.partner_id`.
3. **Primary Warehouse Feasibility:** No `is_primary` field or equivalent default-hub mechanism exists in `delivery_hubs` today. Adding an `is_primary = Column(Boolean, default=False, nullable=False)` requires an Alembic migration with a partial unique index (`uq_partner_active_primary_hub`) enforcing at most one active primary warehouse per Partner Organization. Existing 198 Partner-owned hubs must not be arbitrarily altered; a safe non-destructive migration strategy is detailed herein.
4. **All-Authorized-Hub Stock-In Verified:** The existing `POST /api/v1/inventory/partner/stock-in` in `routers/inventory.py` already supports all three hub categories:
   - Partner-owned hubs (`hub.partner_id == resolved_partner_id`).
   - Affiliated Dealer hubs (`hub.dealer.partner_id == resolved_partner_id`).
   - Central hubs (`hub.dealer_id IS NULL AND hub.partner_id IS NULL`).
   It acquires row-level locks on `ProductInventory` via `.with_for_update()`, generates immutable `StockMovement(MovementType.RESTOCK)` audit records, and strictly preserves hub and inventory ownership without cross-tenant mutation.
5. **Type A Auction Source Selection:** In `services/auction_service.py` and `CreatorAuctionFormScreen.tsx`, auction stock validation and reservation query the exact same `(product_id, hub_id)` inventory records as stock-in. When `is_primary` is implemented, the auction form can pre-select the Partner's primary warehouse while still permitting creators to choose any authorized hub.
6. **Zero Impact on Dealer / Type B Workflows:** Type B auctions (Dealer-to-Customer) and Dealer showroom inventory rely on `dealer_id` and `models/showroom.py` / `routers/dealers.py`, remaining completely isolated and regression-free.

---

## 2. Verification of Previous Claims Against Current Code

Every relevant finding from `MULIKART_PARTNER_WAREHOUSE_ARCHITECTURE_INVESTIGATION.md` was cross-checked against actual repository files:

| Claim from Previous Investigation | Verified Code Location | Status & Notes |
|---|---|---|
| **Partner Org Onboarding:** Platform Super Admin creates Partner via `POST /superadmin/partners` | `Ecom_Backend_API/routers/partners.py` (lines 28–44) | **Verified.** Endpoint requires `UserRole.SUPER_ADMIN`. License key uniqueness validated. |
| **Partner Admin Detachment:** Partner Admin user is not created automatically during Partner creation | `Ecom_Backend_API/routers/partners.py` vs `routers/admin.py` | **Verified.** `create_partner` only touches `partners`. User accounts are provisioned separately via `POST /admin/users`. |
| **Multi-User Partner Model:** Multiple users can share the same `partner_id` with no database unique constraint | `Ecom_Backend_API/models/user.py` (lines 73, 83) | **Verified.** `partner_id` is a standard FK without unique constraint. Relationship is `backref="users"`. |
| **Organization Deactivation Cascade:** Deactivating Partner blocks all linked staff from logging in | `Ecom_Backend_API/routers/auth.py` (lines 122–124) | **Verified.** Authenticated user login checks `if user.partner and not user.partner.is_active: raise 403`. |
| **DeliveryHub Partner Ownership:** `delivery_hubs` table has `partner_id` FK | `Ecom_Backend_API/models/hub.py` (line 14), migration `p1a2b3c4d5e6` | **Verified.** `partner_id = Column(Integer, ForeignKey('partners.id', ondelete='SET NULL'))`. |
| **Missing Partner Warehouse CRUD:** No Partner warehouse creation API exists | Search across all `routers/*.py` | **Verified.** Only `routers/dealers.py` has `POST /dealers/hubs`. No partner equivalent exists. |
| **Live Database Counts:** 1,325 Partners, 1,324 Partner Users, 2,272 Hubs (198 with `partner_id`, 2,074 with `dealer_id`) | Live SQLite / DB audit query | **Verified.** Exactly 198 Partner-owned hubs exist across 132 partners (66 have 1 hub; 66 have 2 hubs). |

---

## 3. Partner Warehouse Creation Readiness

### 3.1 Data Model Capability: `models/hub.py`
`DeliveryHub` is fully equipped to represent Partner-owned physical warehouses without creating a separate database table.
- **Ownership Separation:** For Partner warehouses, `partner_id` must be set (`Integer`) and `dealer_id` must remain `NULL`.
- **Required Fields for a Valid Hub:**
  - `name` (String, Not Null) — e.g., "Alpha Central Logistics Hub"
  - `address` (String, Not Null) — e.g., "Plot 42, Sector 8, Industrial Area"
  - `city` (String, Nullable but highly recommended for routing)
  - `state` (String, Nullable)
  - `pincode` (String, Nullable)
  - `is_active` (Boolean, default True)
  - `is_showroom` (Boolean, default False; must be `False` for Partner warehouses)
  - `hub_type` (String, Nullable; should be set to `"Warehouse"`)
  - `capacity` (String, Nullable)
  - `operating_hours` (String, Nullable)
  - `contact_person` (String, Nullable)
  - `phone` (String, Nullable)
  - `created_by` / `updated_by` (Integer, references `users.id`)

### 3.2 Authorization & Oversight
- **Partner Staff Authorization:**
  Any user with `current_user.partner_id IS NOT NULL` and a valid Partner role (e.g., `PARTNER_CATALOG_MANAGER`, `PARTNER_BACKOFFICE`, `PARTNER_LOGISTICS_SPECIALIST`) or an Admin assigned to that Partner can perform warehouse CRUD for their organization.
- **Super Admin Oversight:**
  Platform Super Admins (`UserRole.SUPER_ADMIN`, `UserRole.ADMIN`) must retain authority to create, inspect, update, or deactivate warehouses for any Partner by passing `partner_id` in path parameters.
- **Reuse of Existing Validation:**
  State and country linkage validation from `routers/dealers.py` lines 3377–3381 (`StateModel.id == payload.state_id, StateModel.country_id == payload.country_id`) can be directly ported into the Partner warehouse router.

### 3.3 Proposed API Endpoints (Phase 1)
To prevent polluting Dealer routes, create `routers/partner_warehouses.py`:
- `POST /api/v1/partner/warehouses` — Create a new warehouse for the authenticated Partner (or specified partner if Super Admin).
- `GET /api/v1/partner/warehouses` — List all warehouses owned by the Partner with live inventory metrics.
- `GET /api/v1/partner/warehouses/{hub_id}` — Get single warehouse details including stored SKU breakdown.
- `PUT /api/v1/partner/warehouses/{hub_id}` — Update warehouse details (name, operating hours, capacity, contact).
- `POST /api/v1/partner/warehouses/{hub_id}/set-primary` — Designate as primary warehouse.
- `DELETE /api/v1/partner/warehouses/{hub_id}` — Deactivate warehouse (soft delete with inventory & auction commitment validation).

---

## 4. Primary Warehouse Feasibility & Migration Strategy

### 4.1 Requirement
Business Decision #6 states: **"Each Partner should have one primary warehouse."**
Currently:
- `DeliveryHub` has **no `is_primary` column**.
- Live data audit shows **198 Partner-owned hubs across 132 partners**:
  - 66 partners own exactly 1 warehouse.
  - 66 partners own exactly 2 warehouses.
  - 1,193 partners currently have 0 warehouses.

### 4.2 Proposed Schema Modification
Add column to `delivery_hubs`:
```python
is_primary = Column(Boolean, nullable=False, default=False, server_default=sa.text("false"))
```

### 4.3 Database Constraint & Race Condition Protection
To guarantee data integrity across concurrent requests:
1. **PostgreSQL Partial Unique Index:**
   ```sql
   CREATE UNIQUE INDEX uq_partner_active_primary_hub
   ON delivery_hubs (partner_id)
   WHERE partner_id IS NOT NULL AND is_active = true AND is_primary = true;
   ```
   *Note for SQLite fallback in test environments:* Enforce atomic transaction locking in the service layer using `SELECT ... FOR UPDATE` or explicit application-level atomic toggle.
2. **Atomic Set-Primary Transaction:**
   When setting a hub as primary:
   ```python
   async with db.begin():
       # Reset any existing primary hub for this partner
       await db.execute(
           update(DeliveryHub)
           .where(DeliveryHub.partner_id == partner_id, DeliveryHub.is_primary == True)
           .values(is_primary=False)
       )
       # Set new primary
       target_hub.is_primary = True
   ```
3. **Primary Warehouse Deactivation Rule:**
   - If a Partner attempts to deactivate their primary warehouse (`is_active = False`), the backend must either:
     - Require assigning another active warehouse as primary first; OR
     - If it is the Partner's only warehouse, permit deactivation while resetting `is_primary = False`.

### 4.4 Non-Destructive Migration Strategy for Existing Records
To strictly honor the instruction **"Do not arbitrarily choose primary warehouses for existing records"**:
1. **Schema Upgrade Default:** The migration will add `is_primary` with default `False`. All existing 198 records will safely have `is_primary = False`.
2. **Explicit User Designation:**
   - For Partners with 0 or multiple warehouses, the UI will display a badge: `"No Primary Warehouse Set"`.
   - The Partner Admin or Super Admin can explicitly click `"Set as Primary"` on their chosen facility.
   - When a Partner creates their **first warehouse ever**, the creation endpoint will automatically default `is_primary = True`.

---

## 5. All-Authorized-Hub Stock-In Rules Verification

### 5.1 Code Path Audit: `routers/inventory.py` (`partner_stock_in`)
We traced `POST /api/v1/inventory/partner/stock-in` (lines 515–665). The actual authorization sequence operates as follows:

```mermaid
flowchart TD
    A["Inbound Stock-In Request<br/>(product_id, hub_id, qty, ref_type)"] --> B{"Quantity > 0?"}
    B -- No --> B_Err["400 Bad Request: Quantity must be > 0"]
    B -- Yes --> C["Resolve Partner Identity<br/>(current_user.partner_id or Super Admin override)"]
    C --> D{"Product Approved &<br/>product.partner_id == resolved_partner_id?"}
    D -- No --> D_Err["403 Forbidden: Product does not belong to partner"]
    D -- Yes --> E["Fetch DeliveryHub by hub_id & Verify hub.is_active"]
    E --> F{"Hub Category Check"}
    
    F -->|Category 1: Direct Partner Hub| G1{"hub.partner_id == resolved_partner_id?"}
    G1 -- Yes --> H["Authorized: Partner Warehouse"]
    G1 -- No --> G1_Err["403 Forbidden: Hub not authorized for partner"]
    
    F -->|Category 2: Affiliated Dealer Hub| G2{"hub.dealer.partner_id == resolved_partner_id?"}
    G2 -- Yes --> H2["Authorized: Affiliated Dealer Hub"]
    G2 -- No --> G2_Err["403 Forbidden: Belongs to unaffiliated dealer"]
    
    F -->|Category 3: Central Platform Hub| G3{"hub.dealer_id IS NULL AND<br/>hub.partner_id IS NULL?"}
    G3 -- Yes --> H3["Authorized: Central Platform Hub"]
    
    H & H2 & H3 --> I["Acquire Row Lock with SELECT ... FOR UPDATE<br/>on ProductInventory(product_id, hub_id)"]
    I --> J["Atomically increment physical stock"]
    J --> K["Generate StockMovement(MovementType.RESTOCK)<br/>with user_id, reference_type, audit notes"]
    K --> L["Commit DB Transaction & Return 200 OK"]
```

### 5.2 Verification Findings
1. **Category 1 (Partner-Owned Hub):** Verified lines 598–602. Rejects if `hub.partner_id != resolved_partner_id`.
2. **Category 2 (Affiliated Dealer Hub):** Verified lines 603–612. Checks `dealer.partner_id == resolved_partner_id`. Prevents stocking into rival dealer hubs.
3. **Category 3 (Central Platform Hub):** Verified. If `hub.partner_id IS NULL` and `hub.dealer_id IS NULL`, it passes authorization.
4. **Row Locking & Race Protection:** Lines 614–618 execute `.where(ProductInventory.product_id == product.id, ProductInventory.hub_id == hub.id).with_for_update()`. Prevents lost updates under concurrent load.
5. **Ownership Immutability:** Stock-in **never mutates `hub.partner_id` or `hub.dealer_id`**. The hub retains its immutable owner; only inventory quantity is credited.
6. **Stock Movement Audit:** Lines 637–650 create an immutable `StockMovement` row tracking user ID, reference type, quantity, and before/after balances.

---

## 6. Type A Auction Source Warehouse Rules

### 6.1 Current Behavior in `CreatorAuctionFormScreen.tsx`
- **Authorized Hubs Query:** Form calls `inventoryService.getPartnerAuthorizedHubs(partnerId)` which invokes `GET /api/v1/inventory/partner/hubs`.
- **Selector Rendering:** Renders the searchable warehouse dropdown trigger:
  - Default: `"Select a source warehouse"`
  - Selection: Displays warehouse name and city.
- **Stock Lookup:** Whenever `productId` and `hubId` are selected, `fetchProductStock(productId, hubId)` fetches live physical and committed auction inventory.

### 6.2 Backend Validation in `services/auction_service.py`
In `validate_product_and_inventory` (lines 483–507):
- If `hub_id` is supplied on auction creation:
  - Verifies `hub.is_active == True`.
  - If `creator_role == "PARTNER"`, enforces that `hub.partner_id == partner_id` OR `hub.dealer.partner_id == partner_id` OR Central Hub.
  - Queries `get_available_uncommitted_inventory(product_id, hub_id)` to ensure:
    $$\text{Available Stock} = \text{Physical Stock at Hub} - \text{Committed Auction Stock} \ge \text{Requested Total Qty}$$
- If inventory is insufficient, it raises `400 Bad Request: Insufficient available uncommitted inventory`.

### 6.3 Proposed Defaulting & Selection Rules
1. **Auto-Selection of Primary Warehouse:**
   - When the user selects a Product in `CreatorAuctionFormScreen.tsx`:
   - If the Partner has a warehouse with `is_primary === true`, the form will **automatically pre-populate `hubId` with the primary warehouse ID**.
   - If no primary warehouse is set, it falls back to the first authorized direct partner hub, or leaves it blank (`"Select a source warehouse"`).
2. **User Override Retained:**
   - The user can click the compact selector at any time to choose any other authorized partner warehouse, affiliated dealer hub, or central hub.
3. **Type B Isolation:**
   - Type B auctions continue to filter strictly by Dealer showrooms/hubs (`is_showroom == True` or `dealer_id == current_dealer.id`).

---

## 7. Frontend Implementation Readiness

### 7.1 Screen Architecture & Placement
In `Ecom_Frontend_App`, the Partner Portal is integrated within `navigation/AdminNavigator.tsx` for administrative and catalog roles:

```mermaid
graph LR
    A["Partner Dashboard / Admin Navigation"] --> B["ManagePartnerWarehousesScreen.tsx<br/>(NEW - Dedicated Warehouse Management)"]
    B --> C["Add / Edit Warehouse Modal<br/>(Name, Address, City, Contact, Hours)"]
    B --> D["Set as Primary Action<br/>(POST /partner/warehouses/{id}/set-primary)"]
    B --> E["View Inventory Breakdown<br/>(Live SKUs stored at this warehouse)"]
    
    A --> F["PartnerB2BProductsScreen.tsx<br/>(Stock-In Modal respects primary warehouse)"]
    A --> G["CreatorAuctionFormScreen.tsx<br/>(Auction Source Hub pre-selects primary warehouse)"]
```

### 7.2 Design System Adherence
The proposed `ManagePartnerWarehousesScreen.tsx` will strictly reuse the application's established design palette:
- **Brand Colors:** Primary Purple `#7C3AED`, Dark Text `#0F172A`, Card Background `#FFFFFF`, Canvas `#F8FAFC`.
- **Badges:** Primary Warehouse (`#F3E8FF` background with `#7C3AED` text and star icon), Active/Inactive indicator pills (`#DCFCE7` / `#FEE2E2`).
- **Responsive Layout:** Compatible with both Mobile (ScrollView, touchable cards) and Desktop/Web (responsive grid, search bar).

---

## 8. Security & Regression Risk Analysis

| Risk Area | Threat / Failure Mode | Mitigating Architecture in Proposed Plan |
|---|---|---|
| **Cross-Partner Injection** | Malicious user passes `partner_id` of another organization in warehouse CRUD | Backend strictly ignores client-supplied `partner_id` for partner roles and binds `partner_id = current_user.partner_id`. Only Super Admins can pass arbitrary `partner_id`. |
| **Cross-Tenant Hub Mutation** | Updating or deleting a hub that belongs to another Partner or a Dealer | All warehouse updates/deletes enforce `.where(DeliveryHub.id == hub_id, DeliveryHub.partner_id == current_user.partner_id)`. Returns 404 if not found under that partner. |
| **Inventory Stranding / Deletion** | Deactivating a warehouse that holds active physical stock or auction reservations | Backend checks `ProductInventory.stock > 0` and committed auction reservations before permitting warehouse deactivation. Warns user if stock remains. |
| **Primary Warehouse Race Condition** | Two staff members simultaneously setting different hubs as primary | Enforce atomic transaction reset + partial unique index `uq_partner_active_primary_hub`. |
| **Dealer Showroom Hub Regression** | Partner CRUD accidentally modifying dealer hubs (`dealer_id IS NOT NULL`) | Partner warehouse CRUD routes explicitly query `WHERE DeliveryHub.partner_id IS NOT NULL AND DeliveryHub.dealer_id IS NULL`. Dealer routes remain completely separate. |
| **Type B Auction Stock Regression** | Dealer auctions accidentally reserving Partner warehouse stock | Type B validation in `AuctionService` requires `creator_role == 'DEALER'` and verifies `hub.dealer_id == dealer.id`. |

---

## 9. Exact Files Proposed for Future Modification (Phase 1)

> [!IMPORTANT]
> None of the following files have been modified in Phase 0. This list represents the planned scope for Phase 1 implementation.

### Backend (`Ecom_Backend_API`)
1. **`models/hub.py`**:
   - Add `is_primary = Column(Boolean, nullable=False, default=False)`.
2. **`alembic/versions/xxxx_add_is_primary_to_delivery_hubs.py`**:
   - Migration adding `is_primary` column and partial unique index on `delivery_hubs(partner_id)`.
3. **`schemas/hub.py` (or `schemas/partner_warehouse.py`)**:
   - Define `PartnerWarehouseCreate`, `PartnerWarehouseUpdate`, `PartnerWarehouseResponse`.
4. **`routers/partner_warehouses.py` (New File)**:
   - Implement complete CRUD (`POST`, `GET`, `PUT`, `DELETE`, `POST /{id}/set-primary`).
5. **`routers/__init__.py` & `main.py`**:
   - Register `partner_warehouses_router` under prefix `/api/v1/partner/warehouses`.
6. **`services/auction_service.py`**:
   - Enhance warehouse validation and defaulting helper.

### Frontend (`Ecom_Frontend_App`)
1. **`services/inventoryService.ts`**:
   - Add API methods: `getPartnerWarehouses`, `createPartnerWarehouse`, `updatePartnerWarehouse`, `setPrimaryPartnerWarehouse`, `deletePartnerWarehouse`.
2. **`screens/admin/ManagePartnerWarehousesScreen.tsx` (New File)**:
   - Dedicated Partner warehouse management dashboard with search, cards, badges, and Add/Edit modal.
3. **`navigation/AdminNavigator.tsx`**:
   - Register route `ManagePartnerWarehouses`.
4. **`screens/dealer/CreatorAuctionFormScreen.tsx`**:
   - Update default warehouse selection to automatically pick `is_primary` warehouse while retaining full manual selection capability.
5. **`screens/admin/PartnerB2BProductsScreen.tsx`**:
   - Pre-select primary warehouse in Stock-In modal for convenience.

---

## 10. Recommended Implementation Sequence (Phase 1 → Phase 3)

```mermaid
graph TD
    subgraph Phase 1: Backend Architecture
        A1["1. Alembic Migration:<br/>Add is_primary to delivery_hubs"] --> A2["2. Schemas & Models:<br/>Define PartnerWarehouseCreate/Response"]
        A2 --> A3["3. Router Implementation:<br/>routers/partner_warehouses.py (CRUD + set-primary)"]
        A3 --> A4["4. Automated Test Suite:<br/>test_partner_warehouse_management.py"]
    end
    
    subgraph Phase 2: Frontend Warehouse Management
        B1["5. API Service Layer:<br/>Extend inventoryService.ts"] --> B2["6. Dedicated UI Screen:<br/>ManagePartnerWarehousesScreen.tsx"]
        B2 --> B3["7. Navigation Integration:<br/>Register in AdminNavigator & Partner Header"]
    end
    
    subgraph Phase 3: Workflow Integration & Verification
        C1["8. Auction Form Enhancement:<br/>Pre-select primary warehouse in CreatorAuctionForm"] --> C2["9. Catalog Stock-In Enhancement:<br/>Pre-select primary warehouse in PartnerB2BProducts"]
        C2 --> C3["10. End-to-End Verification:<br/>TypeScript checks + Pytest + Verification Report"]
    end
    
    A4 --> B1
    B3 --> C1
```

---

## 11. Unresolved Business Decisions / Clarifications

Before Phase 1 code changes are authorized, please confirm:
1. **Warehouse Address Geocoding:** Should warehouse creation require latitude/longitude coordinates (`lat_long`), or remain optional text address with city/pincode? *(Recommendation: Optional text address with city and 6-digit pincode).*
2. **Warehouse Deletion Policy:** If a warehouse has 0 stock and 0 pending auctions, should deletion perform a **soft delete** (`is_active = False`) or a permanent database deletion? *(Recommendation: Always soft delete via `is_active = False` to preserve historical order fulfillment logs).*
