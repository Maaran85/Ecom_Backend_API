# MuliKart Partner Organization, Partner Admin & Warehouse Architecture Investigation Report

**Date:** 2026-11-15  
**Platform:** MuliKart Multi-Organization B2B & B2C E-Commerce  
**Scope:** Architecture Investigation Only (No Code, Schema, or Migration Edits)  
**Repositories:**
- Backend: `Ecom_Backend_API`
- Frontend: `Ecom_Frontend_App`

---

## Executive Summary

This investigation audits the existing multi-tenant architecture of MuliKart across its database models, schemas, REST routers, permissions, frontend screens, and live database state. The objective is to identify how Partner Organizations, Partner Admins, Warehouses, and Product Inventory are structured, who owns what, where capabilities exist, and what is currently missing before implementing formal Partner Warehouse Management.

### Key Takeaways
1. **Partner Organization Onboarding:** Created exclusively by Platform Super Admins via `POST /superadmin/partners` (`routers/partners.py`) and managed through `ManagePartnersScreen.tsx`. There is **no automatic Partner Admin account created** during organization onboarding; user creation is a separate process.
2. **Account Structure:** In the `users` table, `partner_id` is a nullable foreign key. **There is no unique constraint on `users.partner_id`**. The schema natively supports multiple user accounts belonging to the same Partner Organization. The backend defines 10 specialized Partner roles (`PARTNER_CATALOG_MANAGER`, `PARTNER_BACKOFFICE`, `PARTNER_SUPPORT_MANAGER`, etc.).
3. **Delivery Hubs & Warehouse Architecture:** All physical locations (Warehouses, Fulfillment Hubs, Dealer Showrooms) are unified in the `delivery_hubs` table. Recent migration `p1a2b3c4d5e6` added `partner_id` (FK to `partners.id`, nullable). **Currently, there is no CRUD API or frontend screen for a Partner or Admin to create or manage Partner-owned warehouses.** Dealer hubs are created automatically or via `/dealers/hubs`, but Partner warehouses currently only exist via manual database seeding or test fixtures.
4. **Live Data Audit:** The live database holds **1,325 Partner Organizations**, **1,324 Partner Users** (currently all assigned the `PARTNER_CATALOG_MANAGER` role, exactly 1 user per partner with an active user), **2,272 DeliveryHubs** (198 with `partner_id`, 2,074 with `dealer_id`, 0 pure unassigned central hubs), and **43 ProductInventory records** holding 3,750 physical units across Partner-owned warehouses.

---

## 1. Current Partner Organization Onboarding Workflow

### Workflow Overview
Partner Organizations represent manufacturer / supplier brand entities on MuliKart that supply inventory, sponsor Type A auctions, and fulfill wholesale stock to affiliated Dealers.

```mermaid
sequenceDiagram
    autonumber
    actor SuperAdmin as Platform Super Admin
    participant Frontend as ManagePartnersScreen.tsx
    participant Router as routers/partners.py
    participant DB as Database (partners table)

    SuperAdmin->>Frontend: Opens Manage Partners screen (/admin/partners)
    SuperAdmin->>Frontend: Clicks "Add Partner" & inputs organization metadata
    Frontend->>Router: POST /superadmin/partners (Requires role: SUPER_ADMIN)
    Router->>DB: Validates license_key uniqueness & inserts Partner record
    DB-->>Router: Partner created (id, partner_name, is_active=True)
    Router-->>Frontend: 201 Created (PartnerResponse)
    Note over SuperAdmin, DB: PARTNER ADMIN IS NOT CREATED HERE (Separate step)
```

### Database Entity: `models/partner.py`
Stored in the `partners` table with the following key attributes:
- `id` (Integer, Primary Key)
- `partner_name` (String(255), Not Null)
- `support_email` (String(255), Nullable)
- `support_phone` (String(50), Nullable)
- `address`, `city`, `state`, `pincode`, `tax_id`, `logo_url`
- Platform Licensing: `license_key` (Unique, Nullable), `plan_type` (`Basic`, `Professional`, `Enterprise`), `valid_until` (DateTime), `max_dealers` (Integer, default 10)
- `is_active` (Boolean, default True)
- `created_at`, `updated_at`

### REST Endpoints: `routers/partners.py` (mounted at `/superadmin/partners`)
- `GET /` — List all Partner Organizations (Requires `SUPER_ADMIN`).
- `POST /` — Create Partner Organization (Requires `SUPER_ADMIN`). Validates license key uniqueness.
- `PUT /{partner_id}` — Update organization details or toggle `is_active` (Requires `SUPER_ADMIN`).
- `DELETE /{partner_id}` — Soft-deactivates if Dealers are linked; hard-deletes if no Dealers exist.

### Frontend Management Screen
- Path: `Ecom_Frontend_App/screens/admin/ManagePartnersScreen.tsx`
- Accessible to Super Admin.
- Provides search, pagination, modal form for organization fields, status toggle switch, and delete confirmations.

### Partner Admin Account Linking
- **Is the Partner Admin created automatically during organization onboarding?** **NO.**
- Creation is completely detached. A Super Admin or Platform Admin must navigate to `ManageAdminUserFormScreen.tsx` (`/admin/users`) or invoke `POST /admin/users` to create a `User` record with `partner_id = <partner.id>`.

---

## 2. Partner Admin Account Structure

### Database Model: `models/user.py`
The `users` table contains the following linkage attributes:
```python
dealer_id = Column(UUID(as_uuid=True), ForeignKey('dealers.id'), nullable=True)
hub_id = Column(Integer, ForeignKey('delivery_hubs.id'), nullable=True)
logistics_partner_id = Column(Integer, ForeignKey('logistics_partners.id'), nullable=True)
partner_id = Column(Integer, ForeignKey('partners.id'), nullable=True)
supervisor_id = Column(Integer, ForeignKey('users.id'), nullable=True)
```

### Account Relationship Constraints
1. **Can one Partner Organization have multiple Partner Admin accounts?** **YES.**
   - There is **no unique constraint** on `users.partner_id`.
   - The relationship in `models/user.py` is defined as `partner = relationship("Partner", backref="users", foreign_keys=[partner_id])`.
   - Any number of `User` rows can share the same `partner_id`.
2. **Defined Partner Roles (`UserRole` Enum in `models/user.py`):**
   MuliKart has already defined granular departmental roles for Partner organizations:
   - `PARTNER_CATALOG_MANAGER` — Manages products, specifications, images, and catalog approvals.
   - `PARTNER_BACKOFFICE` — Operations and support escalation management.
   - `PARTNER_SUPPORT_MANAGER` — Support supervisory workflows.
   - `PARTNER_HELPDESK_MANAGER` / `PARTNER_HELPDESK_SUPERVISOR` / `PARTNER_HELPDESK_OPERATOR` — Hierarchical helpdesk ticketing.
   - `PARTNER_LOGISTICS_SPECIALIST` — Shipping, logistics coordination, and tracking.
   - `PARTNER_FINANCE_SPECIALIST` — Remittance, escrow, and financial settlements.
   - `PARTNER_TECH_SUPPORT` — System and integration troubleshooting.
   - `ADMIN` / `ADMIN_USER` assigned to a `partner_id` — Often used for general Partner administration.
3. **What happens when a Partner Organization or User is deactivated?**
   - In `routers/auth.py` (lines 122–124):
     ```python
     if user.partner:
         if not getattr(user.partner, 'is_active', True):
             raise HTTPException(status_code=403, detail="Partner account is inactive")
     ```
   - When `partner.is_active == False`, **all users associated with that Partner are blocked from authenticating**, regardless of their individual user status.
   - If an individual user account is deactivated (`user.is_active == False`), only that user is blocked.

---

## 3. Existing Warehouse and Delivery Hub Architecture

### Database Entity: `models/hub.py`
```python
class DeliveryHub(Base):
    __tablename__ = "delivery_hubs"

    id = Column(Integer, primary_key=True, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id", ondelete="CASCADE"), nullable=True, index=True)
    partner_id = Column(Integer, ForeignKey("partners.id", ondelete="SET NULL"), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True, nullable=True)

    name = Column(String, nullable=False)
    address = Column(String, nullable=False)
    city = Column(String, nullable=True)
    state = Column(String, nullable=True)
    state_id = Column(Integer, ForeignKey("states.id"), nullable=True)
    country_id = Column(Integer, ForeignKey("countries.id"), nullable=True)
    pincode = Column(String, nullable=True)
    lat_long = Column(String, nullable=True)
    max_delivery_radius = Column(Float, nullable=True)

    is_active = Column(Boolean, default=True, nullable=False)
    is_showroom = Column(Boolean, default=False, nullable=False)
    notes = Column(String, nullable=True)
    hub_type = Column(String, nullable=True)
    capacity = Column(String, nullable=True)
    operating_hours = Column(String, nullable=True)
    emergency_phone = Column(String, nullable=True)
```

### Ownership Analysis
| Hub Category | `partner_id` | `dealer_id` | How It Is Created Today | Primary Purpose |
|---|---|---|---|---|
| **Dealer Hub / Showroom** | `NULL` | Set (`UUID`) | Auto-created on dealer onboarding (`routers/admin.py`) or via `POST /dealers/hubs` | Local retail fulfillment, dealer showroom inventory |
| **Partner Warehouse** | Set (`Integer`) | `NULL` | Seeding / test fixtures (`alembic/versions/p1a2b3c4d5e6`) | Source inventory for Type A Auctions & wholesale dispatch |
| **Central Platform Hub** | `NULL` | `NULL` | Seeding / migrations | Shared platform cross-docking / regional consolidation |

### Warehouse Findings
1. **Can a Partner own a DeliveryHub?** **YES.** Migration `p1a2b3c4d5e6` added `partner_id` with an explicit foreign key to `partners.id`.
2. **Can one Partner have multiple hubs?** **YES.** The database permits many `delivery_hubs` records to share the same `partner_id`. Live database audit confirms several partners currently have 1 or 2 hubs assigned.
3. **Is there already a Partner Warehouse Creation API?** **NO.**
   - While `POST /dealers/hubs` exists for Dealers, there is **no `POST /api/v1/partners/hubs` or `POST /admin/partners/{id}/hubs` endpoint**.
   - Partner warehouses have only been provisioned programmatically in database seed scripts.
4. **Is there a formal distinction between warehouses and delivery hubs?**
   - Conceptually, they are both rows in `delivery_hubs`.
   - The field `hub_type` exists as a string column (`"Warehouse"`, `"Showroom"`, `"Fulfillment Hub"`), but 99.9% of rows currently have `hub_type = NULL`.
   - `is_showroom = False` designates warehouse/hub status.

---

## 4. Current Frontend Workflow & UI Mapping

```mermaid
graph TD
    A["MuliKart Super Admin"] -->|1. Create Partner Org| B["ManagePartnersScreen.tsx<br/>(/superadmin/partners)"]
    A -->|2. Create Staff User| C["ManageAdminUserFormScreen.tsx<br/>(/admin/users)"]
    C -->|Assigns partner_id + Role| D["Partner User Account"]
    
    D -->|3. Catalog Management| E["PartnerB2BProductsScreen.tsx<br/>(/admin/PartnerB2BProducts)"]
    E -->|Add Stock Action| F["Partner Stock-In Modal<br/>(Calls /inventory/partner/stock-in)"]
    
    D -->|4. Type A Auction Creation| G["CreatorAuctionFormScreen.tsx<br/>(/dealer/CreatorAuctionForm)"]
    G -->|Fetch Authorized Hubs| H["GET /inventory/partner/hubs"]
    G -->|Inline Replenishment| F
    
    style B fill:#e0f2fe,stroke:#0284c7
    style C fill:#e0f2fe,stroke:#0284c7
    style E fill:#f3e8ff,stroke:#7c3aed
    style G fill:#f3e8ff,stroke:#7c3aed
    style F fill:#dcfce7,stroke:#16a34a
```

### Screen Breakdown
1. **Partner Organization Management:**
   - Handled in `ManagePartnersScreen.tsx`.
   - Missing: No button or modal to view, add, or configure warehouses for the selected partner.
2. **Partner Admin User Creation:**
   - Handled in `ManageAdminUserFormScreen.tsx`.
   - If role is set to `admin`, a dropdown allows selecting a `Platform Partner`. However, it does not currently expose granular partner roles (`PARTNER_CATALOG_MANAGER`, `PARTNER_LOGISTICS_SPECIALIST`) in the admin role picker grid unless passed via route parameters (`role === 'helpdesk'`, etc.).
3. **Partner Product Catalog:**
   - Handled in `PartnerB2BProductsScreen.tsx`.
   - Allows Partner Catalog Managers to create products, upload images, define category attributes, and trigger Stock-In.
4. **Partner Auction Creation & Stock Reservation:**
   - Handled in `CreatorAuctionFormScreen.tsx`.
   - Calls `GET /api/v1/inventory/partner/hubs?partner_id=...` to populate the compact searchable warehouse selector.
   - Allows inline stock replenishment via `POST /api/v1/inventory/partner/stock-in`.
5. **Partner Warehouse Management:**
   - **Completely Missing in Frontend.** There is no screen to list, create, edit, or deactivate Partner warehouses.

---

## 5. Existing Inventory & Auction Integration

### Inventory Association & Ring-Fencing
1. **Row-Level Inventory Linkage:**
   - Physical stock is stored in `product_inventory` keyed by `(product_id, hub_id)`.
   - Each row represents physical stock of a specific product at a specific warehouse/hub.
2. **Stock-In Integrity:**
   - Handled by `POST /api/v1/inventory/partner/stock-in` (`routers/inventory.py`).
   - Verifies:
     - Product exists, is approved, and `product.partner_id == current_user.partner_id`.
     - DeliveryHub exists, is active, and is authorized for this partner (`hub.partner_id == partner_id` or belongs to an affiliated dealer or is a central hub).
     - Atomically acquires row lock with `SELECT ... FOR UPDATE` on `ProductInventory`.
     - Creates auditable `StockMovement` with `movement_type = MovementType.RESTOCK`.
3. **Auction Ring-Fencing & Validation:**
   - In `services/auction_service.py`, `validate_product_and_inventory`:
     - Checks total available stock: `Physical Stock at Hub - Committed Auction Stock`.
     - Committed stock aggregates `total_qty` from `PUBLISHED` / `ACTIVE` auctions plus winning quantities from pending `CLOSED` auctions.
   - In `CreatorAuctionFormScreen.tsx`:
     - Selecting a warehouse immediately calls `GET /api/v1/inventory/partner/product/{product_id}/stock?hub_id={hub_id}` and calculates real-time remaining stock.
4. **Current Discrepancy / Risk:**
   - In `routers/inventory.py` (`get_partner_authorized_hubs`), the endpoint returns **both** directly-owned partner hubs AND dealer-affiliated hubs.
   - For Type A auctions, the partner's stock must reside in the **Partner's own warehouse** prior to dispatch, not at a dealer showroom.
   - Lack of explicit warehouse classification (`hub_type = 'Warehouse'` vs `'Dealer Showroom'`) could allow a partner to unintentionally select a dealer hub as a source warehouse if dealer hubs are included in the authorized list.

---

## 6. Live Database & Data Audit

A live read-only audit of the production database yielded the following statistics:

| Entity / Dimension | Live Count | Notes |
|---|---|---|
| **Total Partner Organizations** | **1,325** | Configured in `partners` table |
| **Active Partner Organizations** | **1,325** | `is_active = True` |
| **Total Users with `partner_id`** | **1,324** | All currently assigned `PARTNER_CATALOG_MANAGER` |
| **Partner Admin Distribution** | **1 User / Partner** | Exactly 1,324 partners have 1 user; 1 partner has 0 users |
| **Total DeliveryHubs** | **2,272** | Consolidated in `delivery_hubs` table |
| **Partner-Owned Hubs (`partner_id IS NOT NULL`)** | **198** | Directly designated Partner warehouses |
| **Dealer-Owned Hubs (`dealer_id IS NOT NULL`)** | **2,074** | Dealer showrooms / fulfillment locations |
| **Hubs with Both Partner & Dealer** | **0** | Strict separation maintained |
| **Pure Central Hubs (Neither Partner nor Dealer)** | **0** | All hubs are mapped to an owner |
| **Partners with Partner-Owned Hubs** | **132 Partners** | 66 partners have 1 hub; 66 partners have 2 hubs |
| **ProductInventory Rows in Partner Hubs** | **43** | Totaling **3,750 physical units** |
| **ProductInventory Rows in Dealer Hubs** | **1,199** | Totaling **118,100 physical units** |

---

## 7. Gap Analysis & Missing Capabilities

| Functional Area | Current Backend State | Current Frontend State | Severity |
|---|---|---|---|
| **Partner Warehouse Creation** | Missing dedicated API (`POST /partners/hubs` does not exist) | Missing UI form to register warehouses | **High** |
| **Partner Warehouse Listing & Editing** | Only filtered list in `/inventory/partner/hubs` | Missing dedicated warehouse management view | **High** |
| **Partner Staff / User Management** | Backend supports multiple users & roles via `admin.py` | Admin user form only exposes limited partner roles | **Medium** |
| **Warehouse Type Discrimination** | `hub_type` column exists but is mostly `NULL` | Warehouse selector does not filter by warehouse type | **Medium** |
| **Warehouse Deactivation & Reassignment** | Deleting hub requires checking linked `ProductInventory` | No UI to view stock impacts before deactivating a hub | **Medium** |

---

## 8. Security and Authorization Architecture

1. **Organization Isolation:**
   - In `routers/inventory.py` and `services/auction_service.py`, requests from non-admin users strictly resolve `partner_id` from `current_user.partner_id`.
   - Passing an arbitrary `partner_id` in the request body or query parameter returns `403 Forbidden` if it differs from the authenticated user's organization.
2. **Admin Override:**
   - Platform Super Admins and Admins can act on behalf of any Partner by explicitly supplying `partner_id`.
3. **Database Constraints:**
   - `delivery_hubs.partner_id` has `ondelete="SET NULL"`. If a Partner is deleted, warehouses remain in the table without ownership unless cleaned up.
   - `users.partner_id` has no unique constraint, permitting multi-user partner organizations.

---

## 9. Architectural Evaluation of Partner Admin & Warehouse Models

### Model A: One Partner Admin per Partner Organization, Managing Multiple Warehouses
- **Description:** Enforce exactly 1 primary Partner Admin per Partner Organization. That single admin can create and manage multiple Partner warehouses and products.
- **Fit with Existing System:**
  - Matches the current live data distribution (where 1,324 partners have exactly 1 catalog manager).
  - Simpler access control: all warehouses belong directly to `partner_id`.
- **Limitations:**
  - Inflexible for large partner organizations that have separate warehouse managers, catalog managers, and finance officers.
  - Conflicts with existing `UserRole` enums (`PARTNER_LOGISTICS_SPECIALIST`, `PARTNER_FINANCE_SPECIALIST`, etc.).

---

### Model B: Multiple Partner Admins per Partner Organization, All Managing the Same Partner-Owned Warehouses
- **Description:** Multiple users can be linked to the same `partner_id`. Any user with Partner Admin / Catalog Manager permissions has full administrative access to all warehouses belonging to that Partner Organization.
- **Fit with Existing System:**
  - **Highest architectural alignment.**
  - The database schema already supports multiple users sharing `partner_id`.
  - Warehouses are owned by `partner_id`, not by individual `user_id`.
  - Inventory ring-fencing and stock-in remain cleanly scoped at the organization level (`product.partner_id == hub.partner_id`).
- **Limitations:**
  - Does not restrict specific warehouse staff to specific warehouses (e.g., a warehouse manager in Delhi seeing Mumbai warehouse stock).

---

### Model C: One Primary Partner Admin with Granular Staff Scoped to Specific Warehouses
- **Description:** One primary Partner Admin manages the organization, while partner warehouse staff users have a `hub_id` assigned in `users.hub_id`, restricting their view to only their assigned warehouse.
- **Fit with Existing System:**
  - The `users` table already has `hub_id = Column(Integer, ForeignKey('delivery_hubs.id'))`.
  - More complex backend authorization: queries would need to check `WHERE (user.hub_id IS NULL AND user.partner_id == ...) OR (user.hub_id == ...)`.
- **Limitations:**
  - High initial development overhead.
  - Premature complexity if partners currently operate unified central warehouses.

---

## 10. Final Recommendation & Implementation Roadmap

### Recommendation: **Model B (Organization-Level Multi-Admin & Multi-Warehouse Ownership)**

Model B is the **least disruptive, most robust, and highest-fidelity model** for MuliKart. It directly matches the database design, requires zero breaking schema changes, preserves all existing auction ring-fencing logic, and allows both Super Admin and Partner Staff to manage multiple warehouses seamlessly.

### Proposed Implementation Plan (Pending Approval)

#### 1. Backend Extensions (`Ecom_Backend_API`)
- **Router:** Create `routers/partner_warehouses.py` (or extend `routers/inventory.py` / `routers/partners.py`) providing:
  - `POST /api/v1/partners/{partner_id}/warehouses` — Create a Partner Warehouse (`DeliveryHub` with `partner_id` set, `dealer_id = NULL`, `hub_type = 'Warehouse'`).
  - `GET /api/v1/partners/{partner_id}/warehouses` — List all warehouses owned by the Partner.
  - `PUT /api/v1/partners/{partner_id}/warehouses/{hub_id}` — Update warehouse details (name, capacity, operating hours, address).
  - `DELETE /api/v1/partners/{partner_id}/warehouses/{hub_id}` — Soft-delete / deactivate (validating that no active auction reservations exist).
- **Permissions:** Restricted to `SUPER_ADMIN`, `ADMIN`, or Partner users belonging to that `partner_id`.

#### 2. Frontend Extensions (`Ecom_Frontend_App`)
- **Partner Warehouse Management Screen:**
  - Create `screens/admin/ManagePartnerWarehousesScreen.tsx` (accessible from `ManagePartnersScreen.tsx` for Super Admins, and from the Partner Dashboard for Partner Admins).
  - Provide a clean list showing warehouse name, city, address, operating hours, active status, and current stored inventory volume.
  - Include an "Add Warehouse" modal with fields matching `DeliveryHub`.
- **Warehouse Selector Consistency:**
  - In `CreatorAuctionFormScreen.tsx`, ensure the warehouse selector filters specifically for `hub.partner_id == current_user.partner_id` and `hub_type = 'Warehouse'` to prevent selecting dealer delivery hubs as source warehouses for Type A auctions.

---

## 11. Decisions Requiring Business Confirmation

Before beginning code changes, please confirm:
1. **Warehouse Creation Authority:** Should Partner Admins be permitted to create their own warehouses directly from their partner portal, or should warehouse creation remain restricted to MuliKart Super Admins on behalf of Partners?
2. **Dealer Showroom Stock-In Restriction:** Should Partner Stock-In be strictly confined to Partner-owned warehouses (`hub.partner_id == partner.id`), completely disallowing direct stock-in to Dealer hubs during auction preparation?
3. **Primary Warehouse Designation:** Should one warehouse per Partner be flagged as `is_primary = True` to serve as the default selection in auction forms and catalog stock views?
