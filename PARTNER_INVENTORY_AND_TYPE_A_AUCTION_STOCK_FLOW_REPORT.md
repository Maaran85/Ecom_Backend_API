# Partner Inventory / Stock-In Workflow for Type A Auctions (Partner → Dealer) Implementation Report

**Projects:**
- Backend: `Ecom_Backend_API`
- Frontend: `Ecom_Frontend_App`
- Date: November 15, 2026
- Author: Antigravity Assistant

---

## 1. Executive Summary & Inventory Ownership Model

In Type A B2B Auctions (Partner → Dealer), the **Partner** is the seller and inventory supplier, and the **Dealer** is the buyer. Prior to this implementation:
1. `DeliveryHub` models were strictly owned by dealers (`dealer_id` was non-nullable; `partner_id` was absent).
2. Partners had no native method to receive stock or record stock arrivals (`StockMovement` audit logs).
3. Partner-owned products could not ring-fence or validate available inventory when creating Type A auctions.
4. Auction creation did not verify physical inventory, allowing phantom auctions without available physical stock.

### Architecture & Ownership Invariants
- **Product Ownership:** Handled via single-ownership invariant on `Product` (`partner_id IS NOT NULL, dealer_id IS NULL` for Partner catalog products).
- **Inventory Storage:** Modeled via existing `ProductInventory` records scoped by `(product_id, hub_id)`.
- **Hub Scope for Partners:** Delivery hubs now support `partner_id` (added via migration `p1a2b3c4d5e6`). Authorized fulfillment hubs for a partner include:
  1. Hubs directly owned by the Partner (`hub.partner_id == partner.id`).
  2. Dealer hubs affiliated with the Partner (`dealer.partner_id == partner.id`).
  3. Platform central hubs (`dealer_id IS NULL AND partner_id IS NULL`).
- **Physical vs. Ring-Fenced vs. Available Stock:**
  $$\text{Physical Stock} = \text{ProductInventory.stock}$$
  $$\text{Committed Stock} = \sum_{\text{status} \in \{\text{PUBLISHED}, \text{ACTIVE}\}} \text{Auction.total\_qty}$$
  $$\text{Available Stock} = \max(0, \text{Physical Stock} - \text{Committed Stock})$$
- **Isolation:** Dealers cannot restock or modify Partner inventory via showroom endpoints (`HTTP 404/403`). Partners cannot stock in to unauthorized hubs or other partners' products.

---

## 2. Database Changes & Alembic Migration

### Migration: `p1a2b3c4d5e6_add_partner_id_to_delivery_hubs.py`
- Added column `partner_id` (ForeignKey to `partners.id`, nullable=True, index=True) to table `delivery_hubs`.
- Updated `dealer_id` column to be nullable to support partner fulfillment centers and central hubs.
- Added relationship: `partner = relationship("Partner", backref="hubs")` in `models/hub.py`.
- **Execution:** Successfully applied migration using `alembic upgrade head`.

---

## 3. Backend Implementation Details

### A. Role Permissions (`core/permissions.py`)
- Created `require_partner_or_admin` FastAPI dependency:
  - Validates `user.role in PARTNER_ROLES` with non-null `user.partner_id` OR `user.role in ADMIN_ROLES`.
  - Rejects dealers and unauthenticated/unassociated users with `HTTP 403 Forbidden`.

### B. Schemas (`schemas/inventory.py`)
- `PartnerStockInRequest`: Validates `product_id` (UUID), `hub_id` (int), `quantity` (> 0), optional `partner_id` (for admin proxy), `reference_type`, `reference_id`, and `notes`.
- `PartnerStockInResponse`: Returns receipt confirmation, `stock_before`, `stock_after`, `quantity_added`, and `movement_id`.
- `PartnerProductStockResponse`: Returns `physical_stock`, `reserved_auction_stock`, `available_uncommitted_stock`, and per-hub breakdown.
- `PartnerMovementItem`: Returns movement details, user attribution, reference details, and timestamps.
- `PartnerAuthorizedHubOption`: Returns authorized hub metadata (`id`, `name`, `city`, `state`, `hub_type`).

### C. Endpoints (`routers/inventory.py`)
1. **`GET /api/v1/inventory/partner/hubs`:**
   - Lists fulfillment hubs authorized for the current partner or specified partner (for admin).
2. **`POST /api/v1/inventory/partner/stock-in`:**
   - Enforces product single-ownership (`partner_id`).
   - Enforces approved product status (`is_approved == True`).
   - Enforces destination hub authorization.
   - Applies row-level locking via `.with_for_update()` on `ProductInventory`.
   - Records audit trail in `StockMovement` with `movement_type = MovementType.RESTOCK`.
3. **`GET /api/v1/inventory/partner/product-stock`:**
   - Computes physical, committed, and available uncommitted stock across authorized hubs.
4. **`GET /api/v1/inventory/partner/movements`:**
   - Returns paginated history of stock movements for partner products.

### D. Auction Ring-Fencing & Order Conversion (`services/auction_service.py`)
1. **`validate_product_and_inventory`:**
   - For `creator_role == "PARTNER"`, enforces product ownership, approved status, authorized hub validation, and verifies requested quantity $\le$ available uncommitted stock.
2. **`convert_winner_to_order`:**
   - Consumes reserved physical stock upon auction conclusion and winner order creation.
   - Idempotent: Subsequent calls return existing order without double-deduction.
   - Creates `StockMovement` with `movement_type = MovementType.PURCHASE` and references `order.id`.

---

## 4. Frontend Implementation Details

### A. Inventory Service (`services/inventoryService.ts`)
- Implemented client API bindings:
  - `getPartnerAuthorizedHubs(partnerId?: number)`
  - `partnerStockIn(payload: PartnerStockInPayload)`
  - `getPartnerProductStock(productId: string, partnerId?: number)`
  - `getPartnerStockMovements(productId?: string, page?: number, limit?: number)`

### B. Partner B2B Products Screen (`screens/admin/PartnerB2BProductsScreen.tsx`)
- **Stock-In Modal:**
  - Added Stock-In button (`cube-outline`) on each product card.
  - Loads authorized fulfillment hubs dynamically.
  - Displays real-time current hub stock.
  - Form validation enforces integer quantity $\ge 1$.
  - Allows specifying consignment reference ID, type, and delivery notes.
- **Stock Movement History Modal:**
  - Added Audit Trail button (`time-outline`) on each product card.
  - Displays chronological ledger of stock additions, auction reservations, and order consumptions with user attribution and timestamps.

### C. Creator Auction Form (`screens/dealer/CreatorAuctionFormScreen.tsx`)
- **Fulfillment Hub Integration:**
  - For Partner creators, queries `inventoryService.getPartnerAuthorizedHubs` rather than showroom list.
- **Live Inventory Ring-Fencing Breakdown Card:**
  - Real-time stock querying whenever `productId` and `hubId` are selected.
  - Visual breakdown:
    - **Physical Stock**
    - **Already Reserved in Active/Published Auctions**
    - **Available Uncommitted Stock**
    - **Requested Auction Quantity**
    - **Remaining Stock After Auction**
  - Displays real-time warning banner if requested quantity exceeds available uncommitted stock.
  - Form validation blocks submit if quantity exceeds available uncommitted inventory.

---

## 5. Verification & Test Suite Results

The dedicated verification test suite `tests/test_partner_inventory_and_type_a_auction_stock.py` was executed using Pytest with the PostgreSQL test engine.

### Automated Test Scenarios (11/11 Passed - 100% Green):

| # | Test Scenario | Verified Assertions | Status |
|---|---|---|---|
| 1 | Partner adds stock to authorized Hub | Stock-in creates `ProductInventory` with quantity 100; records `StockMovement` with `MovementType.RESTOCK`. | **PASSED** |
| 2 | Partner cannot add stock to another Partner's product | Partner 1 attempting stock-in on Partner 2 product fails with `HTTP 403 Forbidden`. | **PASSED** |
| 3 | Partner cannot add stock to unauthorized Hub | Attempting stock-in to another partner's private hub fails with `HTTP 403 Forbidden`. | **PASSED** |
| 4 | Dealer cannot modify Partner stock | Dealer calling `partner_stock_in` fails with `HTTP 403`; Dealer calling showroom `add-stock` fails with `HTTP 404`. | **PASSED** |
| 5 | Admin authorized stock receipt | Platform Admin performs stock-in on behalf of Partner with consignment notes; `StockMovement.user_id` records admin. | **PASSED** |
| 6 | Stock visibility in Type A auction | Product shows 100 physical; after publishing 30 qty auction, committed = 30 and available = 70. | **PASSED** |
| 7 | Insufficient stock blocks auction creation | With 20 available units, `validate_product_and_inventory` passes for 20 and raises `HTTP 400` for 21. | **PASSED** |
| 8 | Concurrent auctions cannot over-reserve | Auction 1 reserves 30 of 50; concurrent Auction 2 requesting 30 fails with `HTTP 400` (available: 20). | **PASSED** |
| 9 | Cancelled auction releases stock | Cancelling auction for 40 units restores available uncommitted stock immediately from 0 to 40. | **PASSED** |
| 10 | Winner order conversion consumes stock | Converted winner allocation consumes 20 physical units (100 -> 80); idempotent duplicate calls do not double deduct. | **PASSED** |
| 11 | Type B Dealer inventory remains unchanged | Dealer adding stock to their own showroom and validating Type B auction behaves exactly as before. | **PASSED** |

### Regression Test Suite:
- `tests/test_partner_b2b_product_ownership.py` & `tests/test_dealer_auction_registration_and_bidding.py`:
  - **15 passed, 0 failed** in 138s.

---

## 6. Verification Artifacts & Source Links
- Alembic Migration: [p1a2b3c4d5e6_add_partner_id_to_delivery_hubs.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/alembic/versions/p1a2b3c4d5e6_add_partner_id_to_delivery_hubs.py)
- Hub Model: [models/hub.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/models/hub.py)
- Permissions: [core/permissions.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/core/permissions.py)
- Inventory Schemas: [schemas/inventory.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/schemas/inventory.py)
- Inventory Router: [routers/inventory.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/inventory.py)
- Auction Service: [services/auction_service.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py)
- Frontend Inventory Service: [services/inventoryService.ts](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/services/inventoryService.ts)
- Partner B2B Products Screen: [screens/admin/PartnerB2BProductsScreen.tsx](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx)
- Creator Auction Form: [screens/dealer/CreatorAuctionFormScreen.tsx](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/CreatorAuctionFormScreen.tsx)
- Automated Test Suite: [tests/test_partner_inventory_and_type_a_auction_stock.py](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/tests/test_partner_inventory_and_type_a_auction_stock.py)
