# B2B Product Catalog: Partner Ownership & ADMIN Workflow Investigation Report

**Date:** November 17, 2026  
**Status:** Investigation Complete (Read-Only Forensics)  
**Target Screen:** `/admin/PartnerB2BProducts` (`Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx`)  
**Target Backend:** `POST /api/v1/products` (`Ecom_Backend_API/routers/products.py`)

---

## 1. Executive Summary

This investigation examines why an operational `ADMIN` user is currently required to select a "Partner Organization" (e.g. `Alpha Partner Corp 8d7c17 (Mumbai)`) when clicking **Add Product to Catalog** on the B2B Products screen (`/admin/PartnerB2BProducts`).

### Core Findings:
1. **The Observed Mandate is Driven by Database Constraint and Backend Architecture:**  
   The `products` table has a strict database-level check constraint:
   ```sql
   CONSTRAINT ck_products_exact_single_owner 
   CHECK (((dealer_id IS NOT NULL) AND (partner_id IS NULL)) OR ((dealer_id IS NULL) AND (partner_id IS NOT NULL)))
   ```
   **Platform-owned products (`partner_id IS NULL AND dealer_id IS NULL`) are strictly forbidden by the current PostgreSQL database schema.** Every product in the system is legally and relationally owned either by a specific `Dealer` or a specific `Partner`.
2. **Current Product Split in Database:**
   - Total products: **1,842**
   - Dealer-owned (`dealer_id IS NOT NULL, partner_id IS NULL`): **1,259 (68.3%)**
   - Partner-owned (`partner_id IS NOT NULL, dealer_id IS NULL`): **583 (31.7%)**
   - Platform-owned (`partner_id IS NULL AND dealer_id IS NULL`): **0 (0.0%)**
3. **The Frontend Mandatory Dropdown is an Artifact of Backend Validation:**  
   In `routers/products.py` lines 673–705, when an `ADMIN` creates a product, the backend executes:
   ```python
   elif is_admin:
       if product_in.partner_id:
           db_product.partner_id = product_in.partner_id
       elif product_in.dealer_id:
           db_product.dealer_id = product_in.dealer_id
       elif current_user.partner_id:
           db_product.partner_id = current_user.partner_id
       else:
           raise HTTPException(
               status_code=400,
               detail="Either dealer_id or partner_id must be provided for product ownership."
           )
   ```
   Since all 232 platform `ADMIN` users have `current_user.partner_id = NULL`, any product created by an `ADMIN` without specifying `partner_id` or `dealer_id` is immediately rejected with HTTP 400.
4. **Why `Alpha Partner Corp 8d7c17` Appears:**  
   The frontend calls `GET /api/v1/admin/platform-partners`, which simply does `SELECT * FROM partners` without pagination or sorting. `Alpha Partner Corp 8d7c17` happens to be `id=86` (the lowest ID in the test-generated partner table), and line 180 of `PartnerB2BProductsScreen.tsx` auto-selects `list[0].id` by default.
5. **Divergence From Warehouse Model:**  
   While warehouses (`DeliveryHub`) allow `partner_id IS NULL AND dealer_id IS NULL` (representing Central/Platform Auction Warehouses), the product catalog was intentionally unified in migration `c3d1e2f4a5b6` (`ck_products_exact_single_owner`) to enforce strict two-party tenancy (Partner vs Dealer).

---

## 2. Current Screen Behavior and Root Cause

### Frontend Screen Inspection
- **File:** [`Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx)
- **Lines 175–186:**
  ```typescript
  const fetchPartners = async () => {
      try {
          const res = await api.get('/admin/platform-partners');
          const list = Array.isArray(res.data) ? res.data : [];
          setPartners(list);
          if (list.length > 0 && !selectedPartnerId) {
              setSelectedPartnerId(list[0].id);
          }
      } catch (err) { ... }
  };
  ```
  `fetchPartners` is executed on screen load if `isAdmin` is true. If `selectedPartnerId` is not set, it defaults to the first partner in the list.
- **Lines 921–948 (Modal UI):**
  When `modalMode === 'CREATE'`, the modal renders:
  ```tsx
  {isAdmin ? (
      <View style={styles.inputGroup}>
          <Text style={styles.inputLabel}>Partner Organization *</Text>
          <select
              value={selectedPartnerId}
              onChange={(e) => setSelectedPartnerId(e.target.value ? Number(e.target.value) : '')}
          >
              <option value="">-- Select Partner Organization --</option>
              {partners.map(p => (
                  <option key={p.id} value={p.id}>{p.partner_name}{p.city ? ` (${p.city})` : ''}</option>
              ))}
          </select>
      </View>
  ) : ...}
  ```
- **Lines 570–577 (Save Validation):**
  ```typescript
  const targetPartnerId = getResolvedPartnerId();
  if (!targetPartnerId) {
      Alert.alert(
          "Missing Partner Organization",
          "Please select a Partner Organization to designate product ownership."
      );
      return;
  }
  ```

---

## 3. Complete Frontend API Flow

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Platform ADMIN
    participant Screen as PartnerB2BProductsScreen.tsx
    participant AdminAPI as /api/v1/admin/platform-partners
    participant ProdAPI as /api/v1/products
    participant DB as PostgreSQL Database

    Admin->>Screen: Opens /admin/PartnerB2BProducts
    Screen->>AdminAPI: GET /api/v1/admin/platform-partners
    AdminAPI->>DB: SELECT id, partner_name, city, state FROM partners
    DB-->>AdminAPI: Returns 1,675 partners (starts with id=86 Alpha Partner Corp)
    AdminAPI-->>Screen: 200 OK [ {id: 86, name: "Alpha Partner Corp..."}, ... ]
    Screen->>Screen: Auto-selects selectedPartnerId = 86 (first in list)
    Admin->>Screen: Clicks "Add Product to Catalog"
    Screen->>Screen: Renders Modal with "Partner Organization *" set to #86
    Admin->>Screen: Enters Name, Price, Category, Specs, Images & clicks "Save Product"
    Screen->>ProdAPI: POST /api/v1/products { ...corePayload, partner_id: 86 }
    ProdAPI->>DB: Validates partner #86 exists and is active
    ProdAPI->>DB: INSERT INTO products (partner_id=86, dealer_id=NULL, is_approved=TRUE...)
    DB-->>ProdAPI: Returns created product row
    ProdAPI-->>Screen: 201 Created (Product assigned to partner 86)
```

### Questions Answered:
1. **Where do options come from?** `GET /api/v1/admin/platform-partners`.
2. **Which API loads them?** [`routers/admin.py:465`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/admin.py#L465) (`list_platform_partners`).
3. **Why is the field mandatory?** Because line 571 throws a blocking Alert if `!targetPartnerId`, and backend line 698 throws HTTP 400 if `partner_id` is omitted.
4. **Is it auto-populated?** Yes, line 181 sets `selectedPartnerId(list[0].id)`.
5. **Is `partner_id` passed in the payload?** Yes, line 611 explicitly assigns `partner_id: targetPartnerId`.
6. **Different behavior for ADMIN vs SUPER_ADMIN?** No. Both roles are evaluated identically (`isAdmin = ['admin', 'super_admin'].includes(userRole)`).
7. **Global context vs local?** It uses local state `selectedPartnerId`, with fallback to `filterPartnerId` or `partners[0].id`.
8. **Does stock-in have the same requirement?** Yes. [`routers/inventory.py:575`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/inventory.py#L575) verifies that `product.partner_id == resolved_partner_id`.

---

## 4. Complete Backend Creation Flow

### Endpoint: `POST /api/v1/products`
- **Source:** [`routers/products.py:536–750`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/products.py#L536-L750)
- **Dependency:** `Depends(get_current_active_user)`

### Ownership Resolution Logic:
```python
if is_dealer_user:
    db_product.dealer_id = resolved_d_id
    db_product.partner_id = None
elif is_partner_user:
    db_product.partner_id = resolved_p_id
    db_product.dealer_id = None
    db_product.is_approved = False  # requires admin approval
elif is_admin:
    if product_in.partner_id and product_in.dealer_id:
        raise HTTPException(status_code=400, detail="Cannot specify both")
    if product_in.partner_id:
        # Validates partner exists & active
        db_product.partner_id = product_in.partner_id
        db_product.dealer_id = None
    elif product_in.dealer_id:
        db_product.dealer_id = product_in.dealer_id
        db_product.partner_id = None
    elif current_user.partner_id:
        db_product.partner_id = current_user.partner_id
        db_product.dealer_id = None
    else:
        raise HTTPException(
            status_code=400,
            detail="Either dealer_id or partner_id must be provided for product ownership."
        )
    db_product.is_approved = True  # Admins auto-approve
```

### Constraint Enforcement:
Lines 707–710 enforce:
```python
if (db_product.dealer_id is None and db_product.partner_id is None) or \
   (db_product.dealer_id is not None and db_product.partner_id is not None):
    raise HTTPException(status_code=400, detail="Product must belong to exactly one owner (either dealer or partner).")
```
This mirrors PostgreSQL constraint `ck_products_exact_single_owner`.

---

## 5. Product Ownership Model vs Warehouse Model

| Feature | DeliveryHub (Warehouse) | Product (B2B / Core Catalog) |
|---|---|---|
| **Platform-level entity allowed?** | **YES** (`partner_id IS NULL AND dealer_id IS NULL`) | **NO** (`ck_products_exact_single_owner` prevents this) |
| **Partner-level entity allowed?** | **YES** (`partner_id IS NOT NULL AND dealer_id IS NULL`) | **YES** (`partner_id IS NOT NULL AND dealer_id IS NULL`) |
| **Dealer-level entity allowed?** | **YES** (`dealer_id IS NOT NULL`) | **YES** (`dealer_id IS NOT NULL AND partner_id IS NULL`) |
| **Admin creation scope** | Created with `partner_id = None` (Platform Warehouse) | Must select a Partner or Dealer |
| **Migration history** | Made `partner_id` nullable for central hubs | Added `ck_products_exact_single_owner` via `c3d1e2f4a5b6` |

---

## 6. Database Findings & Verified Evidence

Database queries executed on the live PostgreSQL instance:

```text
Total partners: 1,675
Total products: 1,842

Product ownership split:
- partner_owned: 583
- dealer_owned:  1,259
- platform_owned: 0
- both_owned:     0

Check constraints on products table:
  ck_products_exact_single_owner: 
  CHECK (((dealer_id IS NOT NULL) AND (partner_id IS NULL)) OR ((dealer_id IS NULL) AND (partner_id IS NOT NULL)))

Inventory table:
- Total inventory records: 1,273
- Stock in platform central hubs: 500 units (1 hub record)
- Stock in partner hubs: 6,360 units (71 hub records)
- Stock in dealer showrooms: 118,200 units (1,201 hub records)

Auctions table:
- Total auctions: 3,120
- PARTNER_TO_DEALER auctions: 944
  * Auctions using Partner-owned products: 151
  * Auctions using Dealer-owned products (affiliated dealers): 793
- DEALER_TO_CUSTOMER auctions: 2,176 (all Dealer-owned products)
- Auctions created by ADMIN: 5
```

---

## 7. Inventory and Auction Dependency Analysis

How a product travels through the lifecycle:
$$\text{B2B Catalog} \longrightarrow \text{Stock-In} \longrightarrow \text{Delivery Hub} \longrightarrow \text{Auction Creation} \longrightarrow \text{Settlement}$$

### 1. Inventory Stock-In ([`routers/inventory.py:566–579`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/inventory.py#L566-L579))
```python
if product.partner_id is None:
    raise HTTPException(status_code=400, detail="This product is a Dealer-owned product.")

if product.partner_id != resolved_partner_id:
    raise HTTPException(status_code=403, detail="Product does not belong to this partner organization.")
```
**Impact:** If a product had `partner_id = NULL`, line 566 would treat it as a Dealer product and block partner stock-in.

### 2. Destination Hub Authorization ([`routers/inventory.py:599–612`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/inventory.py#L599-L612))
A partner product can be received into:
- Hubs owned by that partner (`hub.partner_id == resolved_partner_id`).
- Central platform hubs (`hub.partner_id IS NULL AND hub.dealer_id IS NULL`).
- Affiliated dealer hubs (`dealer.partner_id == resolved_partner_id`).

### 3. Type A Auction Creation ([`services/auction_service.py:468–481`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L468-L481))
```python
elif creator_role == "PARTNER":
    if not partner_id or product.partner_id != partner_id:
        raise HTTPException(
            status_code=400,
            detail="Product does not belong to this partner",
        )
```
When an `ADMIN` creates an auction, line 158 sets `partner_id = requested_partner_id or user.partner_id`. If the product is partner-owned, the auction must match that partner's ID.

---

## 8. Identified Security and Data-Integrity Risks

1. **Arbitrary Partner Association Risk:**  
   Because the UI auto-selects `Alpha Partner Corp 8d7c17 (id=86)` without explicit user intent, products created by platform ADMINs are inadvertently legally and relationally assigned to a test Partner record.
2. **Dealer Remittance & Payout Risk:**  
   When auctions close and orders settle, payout estimation and fee calculation reference `product.partner_id` or `product.dealer_id`. Assigning platform products to an arbitrary Partner could route financial records or commission statements to an unintended entity.
3. **Multi-Tenancy Leakage:**  
   If real Partner Catalog Managers log in, they can view and manage products where `partner_id == their_partner_id`. If platform products are assigned to a partner, that partner's staff would see platform products in their catalog.

---

## 9. Evaluation of Options

### Option A — True Platform-Owned Products (`Product.partner_id IS NULL AND dealer_id IS NULL`)
Allow products to exist at the platform level without any partner or dealer association, exactly mirroring the warehouse model.

- **Database Impact:**
  - Must alter constraint `ck_products_exact_single_owner` to permit `(dealer_id IS NULL AND partner_id IS NULL)`.
  - Must write an Alembic migration.
- **Backend Authorization Impact:**
  - Update `routers/products.py` so that `ADMIN` users can create products with `partner_id = None` and `dealer_id = None`.
  - Update `routers/inventory.py` to allow stocking-in platform-owned products into platform warehouses (`DeliveryHub.partner_id IS NULL`).
  - Update `services/auction_service.py` to allow Type A auctions for platform-owned products sourced from platform warehouses.
- **Frontend Impact:**
  - Remove mandatory "Partner Organization" dropdown for `ADMIN` users on `/admin/PartnerB2BProducts`.
  - `ADMIN` creates platform products directly.
- **Pros:** Completely eliminates arbitrary partner selection; aligns with the platform warehouse model; clean architecture.
- **Cons:** Requires schema migration and changes across inventory and auction services.

---

### Option B — Dedicated "MuliKart Platform Partner" Organization
MuliKart operates with a single verified platform Partner record representing MuliKart itself.

- **Database Impact:**
  - No schema changes. `ck_products_exact_single_owner` remains untouched.
  - Requires designating or creating a permanent, canonical `Partner` record (e.g. `MuliKart Platform`, `id = 1` or specified UUID/code).
- **Backend Authorization Impact:**
  - When `current_user.role == ADMIN`, product creation automatically resolves `partner_id` to the canonical Platform Partner ID.
  - No arbitrary dropdown selection.
- **Frontend Impact:**
  - Hide the Partner dropdown for `ADMIN`. Display "Platform Catalog (MuliKart)" as static text.
- **Pros:** Zero database constraint changes; minimal code churn; immediately compatible with existing Type A auction and inventory flows.
- **Cons:** Retains the conceptual coupling that the platform is technically a "Partner".

---

### Option C — Separate Platform Catalog vs Partner Catalog
Maintain two distinct catalogs: one for Platform operational stock (national auctions) and one for third-party Partners.

- **Evaluation:** Over-engineering. MuliKart currently operates as a single platform without multiple independent commercial partners. Maintaining dual models introduces unwarranted complexity.

---

## 10. Summary Comparison Matrix

| Evaluation Dimension | Option A (Platform-Owned Products) | Option B (Canonical Platform Partner) | Option C (Dual Catalogs) |
|---|---|---|---|
| **Database Schema Change** | Yes (Alter `ck_products_exact_single_owner`) | **No (Zero schema changes)** | Major Schema Changes |
| **Alembic Migration** | Yes | **No** | Yes |
| **Inventory Code Changes** | Moderate (`inventory.py`) | **Minimal (already compatible)** | Heavy |
| **Auction Code Changes** | Moderate (`auction_service.py`) | **Minimal (already compatible)** | Heavy |
| **Solves Arbitrary Partner Issue** | Yes | **Yes** | Yes |
| **Implementation Risk** | Medium | **Low** | High |

---

## 11. Files and Functions Requiring Modification for Future Implementation

Depending on the approved direction:

### For Option A:
1. `alembic/versions/xxx_allow_platform_owned_products.py`: Drop and recreate `ck_products_exact_single_owner`.
2. [`models/product.py:121–125`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/models/product.py#L121-L125): Update `CheckConstraint`.
3. [`routers/products.py:673–710`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/products.py#L673-L710): Allow `partner_id=None, dealer_id=None` when `is_admin`.
4. [`routers/inventory.py:566–579`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/inventory.py#L566-L579): Support `product.partner_id is None` for platform inventory stock-in.
5. [`services/auction_service.py:468–481`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L468-L481): Support platform-owned products in `validate_product_and_inventory`.
6. [`screens/admin/PartnerB2BProductsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx): Remove mandatory partner selector for ADMIN.

### For Option B:
1. Backend config/database: Resolve canonical `PLATFORM_PARTNER_ID`.
2. [`routers/products.py:673–705`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/products.py#L673-L705): Default `partner_id` to `PLATFORM_PARTNER_ID` for ADMIN users when omitted.
3. [`screens/admin/PartnerB2BProductsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx): Hide Partner Organization dropdown when role is ADMIN.

---

## 12. Unresolved Questions for Business Clarification

1. **Platform Identity:** Does the business prefer products to be explicitly decoupled from Partners in the database (`partner_id IS NULL`, like platform warehouses), or should products belong to a single designated "MuliKart Platform" Partner entity?
2. **Existing 583 Partner Products:** Many of the 583 existing partner products are linked to test-generated partner IDs (such as `id=86`, `id=1352`, etc.). Should these be reassigned to the canonical platform owner once the architectural direction is chosen?
3. **Future Partner Marketplace:** Will MuliKart in the future onboard true external third-party Partners with separate catalogs, or will all B2B auction products always be platform-owned?
