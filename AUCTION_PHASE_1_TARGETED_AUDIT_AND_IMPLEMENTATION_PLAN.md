# AUCTION MODULE — TARGETED AUDIT AND IMPLEMENTATION PLAN
## Product Creation → Auction Creation → Publication → Dealer / Customer Participation

**Audit Date:** November 14, 2026  
**Auditor:** Principal Enterprise Architect & Financial Systems Auditor  
**Execution Mode:** STRICTLY READ-ONLY (No code, migration, database, or test modifications)  
**Target Codebases:**
- Backend API: `c:\Users\vidhy\OneDrive\Documents\project\freelance\Ecom_Backend_API`
- Frontend App: `c:\Users\vidhy\OneDrive\Documents\project\freelance\Ecom_Frontend_App`

---

## 1. Executive Summary & Verdict

### Overall Audit Verdict: **PARTIAL (STRONG CORE AUCTION ENGINE, CRITICAL PRODUCT CATALOG / INVENTORY COUPLING GAPS & 2 PRODUCTION FINANCIAL BLOCKERS)**

A comprehensive, strictly read-only audit was conducted across the source documents (`5.Auction- Order Management.xlsx`, `4a.order for business.xlsx`, `5-auction.pptx`, `Meeting started 2026_10_20 20_36 IST – Notes by Gemini.docx`), previous audit reports, and the full backend and frontend codebases.

The core auction engine—introduced in the unified auction module (`models/auction.py`, `schemas/auction.py`, `services/auction_service.py`, `routers/auction.py`) and its frontend counterparts (`CreatorAuctionFormScreen.tsx`, `CreatorAuctionsDashboardScreen.tsx`, `BidderAuctionDirectoryScreen.tsx`, `BidderAuctionDetailScreen.tsx`)—implements dynamic greedy quantity allocation, lifecycle scheduling, ring-fenced stock reservation, tenant isolation, and customer privacy protection.

**However, the end-to-end chain from Product Creation to Auction Product Selection exhibits several critical architectural disconnections:**

1. **Partner Admin vs Dealer Product Model Bifurcation:**
   - In the backend core catalog (`models/product.py`), **every `Product` row requires a mandatory `dealer_id: UUID`** (`Product.dealer_id = Column(UUID, ForeignKey("dealers.id"), nullable=False)`). The system has no first-class `partner_id` on the core `products` table.
   - When Partner Admin uses `PartnerB2BProductsScreen.tsx`, it calls legacy `/b2b-products` (`b2b_products` table), which creates wholesale records in a completely separate table that is **not queried** by the auction `ProductSelectorModal.tsx`.
   - In `ProductSelectorModal.tsx`, products are queried via `GET /products/search` (which searches `products`). Products created through `/b2b-products` are completely invisible to the auction product selector!
   - Conversely, when a Dealer creates a product via `AddProductScreen.tsx` (`POST /products`), the product is persisted with `is_approved = False`. Until an Admin explicitly approves it via `AdminProductApprovalsScreen.tsx` and inventory is assigned to a `ProductInventory` hub row, it cannot be selected or scheduled for an auction.
2. **Missing Partner Inventory Association Flow:**
   - There is no automated inventory initialization during product creation. Products are created with zero initial inventory. Inventory must be manually injected via `/inventory/hub/add-stock` or `/admin/products/bulk-stock-update`. If uncommitted stock is 0, `validate_product_and_inventory` in `services/auction_service.py` blocks auction creation with an `HTTPException(400, "Insufficient inventory for auction quantity")`.
3. **Previous Financial Blockers (Persisting in Winner Settlement & Refunds):**
   - **Balance Payment Bypass in Order Conversion ([`services/auction_service.py#L1636-L1637`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L1636-L1637)):** Calling `POST /api/v1/auctions/winners/{id}/convert-to-order` marks the winning balance as paid and generates an order without demanding or validating a Razorpay payment gateway transaction ID or HMAC signature.
   - **Phantom Deposit Refunds for Losing Bidders ([`services/auction_service.py#L1475-L1477`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L1475-L1477)):** When an auction closes, losing bidder registrations are marked `deposit_status = REFUNDED` purely in the database without triggering `razorpay_client.payment.refund()`. Real bidder funds remain captured in the gateway merchant account.

---

## 2. Business Workflow Verification Matrix

### Phase 1: Partner → Dealer Auction Flow

| Workflow Step | Description | Implementation Status | Exact File & Function / Component | Gap / Finding Details |
|---|---|:---:|---|---|
| **1. Product Creation** | Partner Admin creates product with specifications, images, GST, and inventory. | **PARTIAL** | Screen: [`PartnerB2BProductsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx)<br/>API: `POST /b2b-products` vs `POST /products` | Calls legacy `/b2b-products` instead of core `/products`. Core `products` requires `dealer_id` and does not support `partner_id`. No stock is assigned during creation. |
| **2. Inventory & GST Saved** | Specifications, images, GST, and inventory saved. | **PARTIAL** | [`routers/products.py#L535-L827`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/products.py#L535-L827)<br/>[`models/inventory.py#L85`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/models/inventory.py#L85) | GST category and HSN code are saved in core product; however, `ProductInventory` is separate and has 0 stock unless restocked manually. |
| **3. Open Auction Mgmt** | Partner opens Auction Management. | **PASS** | [`navigation/AdminNavigator.tsx#L129-L136`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/navigation/AdminNavigator.tsx#L129-L136)<br/>[`PartnerB2BAuctionsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BAuctionsScreen.tsx) | Navigates to `CreatorAuctionsDashboardScreen` scoped to partner. |
| **4. Product Selection** | Partner selects eligible product from product list. | **FAIL** | [`components/dealer/ProductSelectorModal.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/components/dealer/ProductSelectorModal.tsx)<br/>[`services/productService.ts`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/services/productService.ts) | Queries `/products/search`. Only returns approved dealer products. Products created via `PartnerB2BProductsScreen` are in `b2b_products` table and do not appear. |
| **5. Fill Auction Details** | Partner fills auction form (pricing, MOQ, dates, deposit). | **PASS** | [`screens/dealer/CreatorAuctionFormScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/CreatorAuctionFormScreen.tsx) | All 13+ parameters present: title, description, terms, quantities, MRP, min bid, increment, deposit, balance days, start/end dates. |
| **6. Save as SCHEDULED** | Partner saves auction as `SCHEDULED`. | **PASS** | [`routers/auction.py#L38`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/auction.py#L38)<br/>[`services/auction_service.py#L630-L700`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L630-L700) | Validates timing, pricing, ring-fences stock check, saves with `status = AuctionStatus.SCHEDULED`. |
| **7. Publish Auction** | Partner publishes auction. | **PASS** | [`routers/auction.py#L151`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/auction.py#L151)<br/>[`services/auction_service.py#L1129`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L1129) | Transitions `SCHEDULED → PUBLISHED`, records publication timestamp. |
| **8. Visible to Dealers** | Auction visible to eligible Dealers, hidden from public. | **PASS** | [`services/auction_service.py#L765-L776`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L765-L776)<br/>[`screens/BidderAuctionDirectoryScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/BidderAuctionDirectoryScreen.tsx) | Public customers see only `DEALER_TO_CUSTOMER`. Dealers see `PARTNER_TO_DEALER`. `SCHEDULED` auctions are hidden from all bidders. |
| **9. Dealer Registration** | Dealers view auction, register, select delivery HUB, pay deposit. | **PASS** | [`routers/auction.py#L436, L455`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/auction.py#L436)<br/>[`screens/BidderAuctionDetailScreen.tsx#L561-L586`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/BidderAuctionDetailScreen.tsx#L561-L586) | Checks dealer profile approval, enforces dealer Delivery HUB selection, calculates deposit + 18% GST, verifies Razorpay signature. |
| **10. Dealer Bidding** | Registered Dealers participate in active dynamic bidding. | **PASS** | [`routers/auction.py#L492`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/auction.py#L492)<br/>[`services/auction_service.py#L3021`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L3021) | Atomic row lock (`with_for_update`), single active bid replacement, greedy dynamic quantity allocation. |

---

### Phase 2: Dealer → Customer Auction Flow

| Workflow Step | Description | Implementation Status | Exact File & Function / Component | Gap / Finding Details |
|---|---|:---:|---|---|
| **1. Product Creation/Selection** | Dealer creates or selects eligible product. | **PARTIAL** | Screen: [`AddProductScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/AddProductScreen.tsx)<br/>API: `POST /products` | Product is created with `is_approved = False`. Dealer cannot select their own product until Super Admin approves it via `/admin/products/{id}/approve`. |
| **2. Inventory Availability** | Dealer ensures product has sufficient inventory. | **PARTIAL** | Screen: [`DealerStockScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/DealerStockScreen.tsx)<br/>API: `POST /inventory/hub/add-stock` | Newly created product has 0 inventory by default. Hub manager must add stock before auction can be saved. |
| **3. Open Auction Mgmt** | Dealer opens Auction Management. | **PASS** | [`navigation/DealerNavigator.tsx#L123`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/navigation/DealerNavigator.tsx#L123)<br/>[`screens/dealer/DealerAuctionsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/DealerAuctionsScreen.tsx) | Direct tab in dealer navigator rendering `CreatorAuctionsDashboardScreen`. |
| **4. Product Selection** | Dealer selects eligible product from modal. | **PARTIAL** | [`components/dealer/ProductSelectorModal.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/components/dealer/ProductSelectorModal.tsx) | Modal currently calls `/products/search` without filtering by `dealer_id`. When dealer selects a product owned by another dealer, backend rejects with `HTTP 400: Product does not belong to this dealer`. Frontend modal should pre-filter by current dealer! |
| **5. Create Customer Auction** | Dealer creates auction for Customers. | **PASS** | [`screens/dealer/CreatorAuctionFormScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/CreatorAuctionFormScreen.tsx) | Defaults to `DEALER_TO_CUSTOMER` for dealers. Validates MOQ, MRP, min bid price, increment, deposit, balance days. |
| **6. Save & Publish** | Dealer saves as `SCHEDULED` and publishes. | **PASS** | [`services/auction_service.py#L630, L1129`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L630) | Checks dealer ownership and physical inventory. Transitions to `PUBLISHED`. |
| **7. Visible to Customers** | Auction visible to eligible Customers in directory. | **PASS** | [`services/auction_service.py#L774`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L774)<br/>[`screens/CustomerAuctionsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/CustomerAuctionsScreen.tsx) | Customers and anonymous users can view published/active `DEALER_TO_CUSTOMER` auctions. |
| **8. Customer Registration** | Customers view auction and register. | **PASS** | [`screens/BidderAuctionDetailScreen.tsx#L164-L244`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/BidderAuctionDetailScreen.tsx#L164-L244)<br/>[`routers/auction.py#L455`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/auction.py#L455) | Only allowed while auction is `PUBLISHED`. Requires authenticated customer. |
| **9. Bid for Personal / Business** | Customer selects `Bid for: Personal / Business`. | **PASS** | [`screens/BidderAuctionDetailScreen.tsx#L534-L560`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/BidderAuctionDetailScreen.tsx#L534-L560)<br/>[`services/auction_service.py#L2413-L2440`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L2413-L2440) | If `BUSINESS`, validates customer has verified business profile (`company_name`, `gst_number`). |
| **10. Saved Delivery Address** | Customer selects saved delivery address. | **PASS** | [`screens/BidderAuctionDetailScreen.tsx#L588-L612`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/BidderAuctionDetailScreen.tsx#L588-L612)<br/>[`services/auction_service.py#L2442-L2465`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L2442-L2465) | Validates address ownership. Fetches buyer state for inter/intra-state GST calculation. |
| **11. Deposit & Bidding** | Customer pays deposit (+ GST) and bids in active auction. | **PASS** | [`routers/auction.py#L398, L492`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/auction.py#L398)<br/>[`services/auction_service.py#L3021`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L3021) | Dynamic allocation, live polling updates every 3.5s, outbid notifications. |

---

## 3. Product Creation, Ownership & Inventory Findings

### A. Partner Product Creation Flow
1. **Screen / Entry Point:** [`screens/admin/PartnerB2BProductsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx)
2. **API Called:** `POST /api/v1/b2b-products` (managed by `routers/b2b_products.py`).
3. **Database Model:** `b2b_products.models.B2BProduct` (table `b2b_products`).
4. **Owner:** `partner_id` (foreign key to `partners.id`).
5. **Gaps & Disconnections:**
   - **Table Disconnect:** `b2b_products` is an isolated wholesale table. The auction creation endpoint (`POST /api/v1/auctions`) and schema (`schemas/auction.py#L67`) strictly expect a `product_id: UUID` belonging to the core `products` table (`models/product.py`).
   - **Selector Invisibility:** The `ProductSelectorModal.tsx` queries `GET /api/v1/products/search`, which only scans `products`. Thus, products created by Partner Admin under `PartnerB2BProductsScreen` **never appear in the auction product selector**!
   - **Schema Mismatch:** Core `products` does not have a `partner_id` column. If an Admin creates a core `Product` via `POST /api/v1/products`, the backend router forces `db_product.dealer_id = product_in.dealer_id or 1` ([`routers/products.py#L645`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/products.py#L645)), falsely attributing ownership to Dealer #1 instead of the Partner organization.

### B. Dealer Product Creation Flow
1. **Screen / Entry Point:** Menu `Dealer Products → Add Product` ([`screens/dealer/AddProductScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/dealer/AddProductScreen.tsx)).
2. **API Called:** `POST /api/v1/products` (managed by `routers/products.py#L535`).
3. **Database Model:** `models.product.Product` (table `products`).
4. **Owner:** `dealer_id: UUID` (foreign key to `dealers.id`). Automatically populated from `current_user.dealer_id`.
5. **Specifications & Images:** Category attributes validated against `CategoryAttribute` table. Images uploaded to `/products/upload-image` and stored as JSON array in `Product.images`.
6. **MRP & GST Details:** `hsn_code` and `tax_category_id` are saved. Tax percentage is derived from `TaxCategory` (IGST / CGST + SGST). Selling price and dealer price are validated.
7. **Approval & Inventory Status:**
   - Product is created with `is_approved = False` by default.
   - Initial stock is 0. No `ProductInventory` record is created at product creation time.
   - **Why it fails in Auction Creation:** If a dealer immediately opens `CreatorAuctionFormScreen.tsx`, the product:
     1. Appears in `ProductSelectorModal` (if unapproved products are returned by search).
     2. But backend `validate_product_and_inventory` throws:
        - `HTTP 400: Product is not approved for catalog or auction sale` ([`services/auction_service.py#L463`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L463)).
        - If approved, it throws `HTTP 400: Insufficient inventory for auction quantity across hubs. Available stock: 0 ... requested: 10` ([`services/auction_service.py#L499`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L499)).

---

## 4. Field-by-Field Validation Matrix

| Field | Source Requirements (Excel / PPT / Notes) | Frontend Validation (`CreatorAuctionFormScreen.tsx`) | Backend Validation (`schemas/auction.py` & `auction_service.py`) | Status | Required Correction / Gap |
|---|---|---|---|:---:|---|
| **Auction Type (`Bid to`)** | PPT Slide 1: `Bid to Dealer / Customer`. Excel: Partner creates for Dealer; Dealer creates for Customer. | Role toggle: `PARTNER_TO_DEALER` vs `DEALER_TO_CUSTOMER`. | Validated in `validate_creator_authorization`: Partner/Admin can create Type A; Dealer/Admin can create Type B. | **PASS** | PPT terms it `Bid to`; backend terms it `auction_type`. Accurately aligned. |
| **Title / Auction Name** | Mandatory string, e.g. "Samsung 42 Inch TV". | Checked non-empty; displays "Auction title is required." | `Field(..., min_length=1, max_length=255)`. Sanitized with `.strip()`. | **PASS** | Validated on both sides. |
| **Description** | Detailed product / auction overview. | Optional multi-line input. | `Field(None, description=...)`. Sanitized with `.strip()`. | **PASS** | Saved in database and displayed on bidder cards. |
| **Terms & Conditions** | Mandatory OEM warranty, return policy, delivery conditions. | Pre-filled standard terms; editable. | `Field(None)`. Text column in `auctions` table. | **PASS** | Persisted in DB and displayed on registration modal. |
| **Product Selection** | Must be selected from eligible catalog product list. | Opens `ProductSelectorModal.tsx`. | Validates existence, `is_deleted == False`, `is_approved == True`, and ownership. | **PARTIAL** | Modal doesn't pre-filter by `dealer_id` or include Partner products. |
| **Total Quantity** | Positive integer within available physical stock. | `parseInt(totalQty) > 0`. | `CheckConstraint("total_qty > 0")`. Checked against `get_available_uncommitted_inventory`. | **PASS** | Prevents overselling and verifies physical stock availability. |
| **Min Bid Quantity (MOQ)** | Positive integer `1 <= MOQ <= Total Qty`. | Checked `moq >= 1` and `moq <= totalQty`. | Pydantic validator `validate_min_qty` + DB `CheckConstraint("min_bid_qty <= total_qty")`. | **PASS** | Perfectly enforced. |
| **MRP per Unit** | Positive numeric value. | `parseFloat(mrp) > 0`. | Pydantic `gt=0` + DB `CheckConstraint("mrp_per_unit > 0")`. | **PASS** | Validated. |
| **Min Bid Price** | Positive numeric `<= MRP per Unit`. | Checked `minBid > 0` and `minBid <= mrp`. | Pydantic validator `validate_min_bid_price` + `validate_timing_and_pricing`. | **PASS** | Correctly rejects starting bids above MRP. |
| **Bid Increment** | Positive numeric, default ₹10 or ₹1000. | Checked `inc > 0`. | Pydantic `gt=0` + DB `CheckConstraint("bid_increment > 0")`. | **PASS** | Prevents zero or fractional micro-increments. |
| **BID Deposit** | Yes / No switch toggle. | Switch control toggling `depositEnabled`. | `deposit_enabled: bool`. | **PASS** | Supported. |
| **Deposit Amount** | Required when deposit is enabled; positive numeric. | Checked `dep > 0` if `depositEnabled == true`. | Pydantic validator `validate_deposit` raises ValueError if enabled and `<= 0`. | **PASS** | Per-unit deposit amount validated. |
| **Balance Payable Period** | Default 15 days from close. | `parseInt(balanceDays) > 0`, default 15. | `balance_payment_period_days: int = Field(15, gt=0)` + DB constraint. | **PASS** | Deadline calculated as `close_time + timedelta(days=15)`. |
| **Schedule Start / End** | Start in future (with clock leeway), End > Start. | Validates `startDate` and `endDate > startDate`. | `validate_end_time` + start time not in past (> now - 5m). | **PASS** | Enforced on both ends. |

---

## 5. Publishing, Lifecycle & Audience Discovery Findings

### A. Lifecycle State Transitions
The system strictly enforces the 5 approved statuses:
```mermaid
stateDiagram-v2
    [*] --> SCHEDULED: Creator creates auction
    SCHEDULED --> PUBLISHED: Creator clicks Publish
    SCHEDULED --> CANCELLED: Creator cancels
    PUBLISHED --> ACTIVE: Start Time reached (Scheduler / Sync)
    PUBLISHED --> CANCELLED: Creator cancels
    ACTIVE --> CLOSED: End Time reached (Scheduler / Early Close)
    CLOSED --> [*]
    CANCELLED --> [*]
```

1. **`SCHEDULED`:** Visible **only** to the creator via `GET /api/v1/auctions/creator/my-auctions`. Completely excluded from public bidder APIs ([`services/auction_service.py#L760-L762`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L760-L762)).
2. **`PUBLISHED`:** Visible to eligible bidders in `BidderAuctionDirectoryScreen.tsx`. Registrations and deposit payments are accepted. Bidding is **disabled**.
3. **`ACTIVE`:** Triggered when `now >= scheduled_start_time`. Registrations are **closed**; bidding is **open**. Live console polls every 3.5 seconds.
4. **`CLOSED`:** Triggered when `now >= scheduled_end_time` or creator triggers early closure. Bidding stops. Dynamic quantity allocations become frozen. Winners are materialized into `AuctionWinner` records; unallocated stock is released.
5. **`CANCELLED`:** Allowed only while `SCHEDULED` or `PUBLISHED`. Active auctions cannot be cancelled ([`models/auction.py#L154`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/models/auction.py#L154)). Stock commitments are instantly released.

### B. Audience Isolation Enforcement
- **Public / Bidder API Filter ([`services/auction_service.py#L765-L776`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L765-L776)):**
  - If current authenticated user is a Dealer: queries `auction_type == PARTNER_TO_DEALER`.
  - If current user is a Customer or unauthenticated visitor: queries `auction_type == DEALER_TO_CUSTOMER`.
  - Result: Dealers never see retail customer auctions; Customers never see wholesale partner auctions.
- **Registration Cross-Audience Check ([`services/auction_service.py#L2326-L2410`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L2326-L2410)):**
  - If a Customer attempts `POST /auctions/{id}/register` on a `PARTNER_TO_DEALER` auction: rejected with `HTTP 403: Customer users cannot register for Partner-to-Dealer auctions`.
  - If a Dealer attempts to register on a `DEALER_TO_CUSTOMER` auction: rejected with `HTTP 403: Only customer users can register for Dealer-to-Customer auctions`.
  - Creator self-bidding prevention: if creator user ID matches bidder user ID, rejected with `HTTP 400: Auction creator cannot register for their own auction`.

---

## 6. Registration & Delivery Location Findings

### A. Dealer Registration & HUB Selection (Phase 1)
- **Eligibility:** Authenticated dealer whose record has `is_active == True` and `is_approved == True`.
- **Quantity Validation:** Requested units must satisfy `min_bid_qty <= requested_qty <= total_qty`.
- **HUB Selection:**
  - Screen fetches available dealer delivery hubs via `GET /auctions/{id}/registration-options`.
  - Backend verifies that `delivery_hub_id` belongs to the requesting dealer (`DeliveryHub.dealer_id == dealer.id`) and is active.
- **Deposit Calculation:**
  - Per unit deposit multiplied by `requested_qty`.
  - GST calculated based on dealer hub state and seller hub state (CGST + SGST if intra-state, IGST if inter-state).
  - Verified via Razorpay HMAC signature on `POST /auctions/registrations/{id}/verify-deposit`.

### B. Customer Personal vs Business Registration (Phase 2)
Aligned with `4a.order for business.xlsx` (Sheet 3 & Sheet 4):
- **Eligibility:** Authenticated retail customer (`models/customer_user.py`).
- **Intent Choice:** Screen prompts `Bid for: Personal` or `Bid for: Business (GST Invoice)`.
- **Business Profile Requirement:**
  - If `Bid for: Business`, backend checks `current_user.is_business_profile == True` and existence of `company_name` and `gst_number`.
  - If absent, registration is rejected with `HTTP 400: Customer does not have a verified business profile. Cannot register under BUSINESS intent.`
- **Saved Delivery Address Selection:**
  - Customer must select from their saved addresses (`models/address.py`).
  - If `Bid for: Business`, delivery address company/GST fields are linked, while billing address defaults to the customer business profile.
  - If `Bid for: Personal`, billing and delivery addresses match the selected delivery address.

---

## 7. Discrepancies & Conflicts Between Excel, PPT and Transcript

| Requirement Topic | Excel Specification (`5.Auction` & `4a.order`) | PPT UI Mockup (`5-auction.pptx`) | Gemini Meeting Transcript (`2026_10_20`) | Audit Resolution / Implementation Truth |
|---|---|---|---|---|
| **Auction Creator Roles** | Partner creates for Dealer; Dealer creates for Customer. | Slide 1 note states: "Partner admin can create Bid for Dealer / Customer. Dealer can create Bid for Customer." | Hemanth Kumar confirms: "Partner to dealer and dealer to customer." | Excel takes precedence. Backend allows Admin to create both types, Partner to create Type A, and Dealer to create Type B. |
| **Bidder List Visibility in Live Screen** | Not explicitly mentioned in UI data fields sheet. | Slide 6 shows tabular bidder progression (Bidder A, B, C, D). | Hemanth Kumar explicitly instructs Vidhya: *"Whatever Mani had designed he had all the bidders list below... No bidders bidder list should not be shown. Which bidder is getting what quantity? What price? Nothing."* | **Transcript clarification enforced:** Public live screen `get_public_live_state` excludes all bidder IDs and competitor allocations. Only aggregate high bid, total bids, and personal allocation (`getMyBidAndAllocation`) are returned. |
| **Balance Payment Period** | Sheet "UI data fields" specifies: `Payable period: 15 days`. | Slide 1 specifies: `Balance payable period: 15 days From Auction close date`. | Transcript confirms 15 days before default and forfeiture. | Defaulted to 15 days across backend and frontend. |
| **Deposit Calculation GST** | Sheet "pricing workout": `deposit amount * order qty + gst`. | Slide 4 mentions `Deposit Amount` and payment options. | Transcript notes: "Registrations require entering required quantities and paying calculated deposit amounts with GST." | Enforced in `calculate_deposit` and `TaxService`: Base deposit * qty + 18% GST. |
| **Terminology Discrepancy** | Uses "Auction". | Uses "Bid" and "Auction" interchangeably (e.g. `Bid to`, `Bid Creator`, `Create Bid`). | Uses "Auction" and "Bid". | "Auction" is the container entity; "Bid" is the participant submission. Frontend uses clear labels. |

---

## 8. Financial Production Blockers (Unresolved)

While the product creation to auction bidding flow operates cleanly, the following two financial blockers remain active in the codebase:

> [!CAUTION]
> ### 1. Balance Payment Bypass in Winner Order Conversion
> - **Source Location:** [`services/auction_service.py#L1636-L1637`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L1636-L1637)
> - **Endpoint:** `POST /api/v1/auctions/winners/{winner_id}/convert-to-order`
> - **Defect:** Calling this endpoint immediately sets `winner.payment_status = WinnerPaymentStatus.PAID`, `winner.balance_paid = winner.balance_payable`, and creates an order deducting physical stock. It does **not** accept Razorpay order parameters or verify an HMAC payment signature. Any winning bidder can convert their allocation to a physical shipment order without paying the 85-90% balance!

> [!CAUTION]
> ### 2. Phantom Losing Deposit Refunds
> - **Source Location:** [`services/auction_service.py#L1475-L1477`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/services/auction_service.py#L1475-L1477)
> - **Defect:** When an auction closes, losing bidder registrations are marked `deposit_status = DepositPaymentStatus.REFUNDED` purely in the database. `RazorpayService` contains no refund method (`client.payment.refund`), and no gateway API is called. The UI falsely informs bidders their refund has been processed, but money remains in the company gateway account.

---

## 9. Comprehensive Step-by-Step Implementation Plan

To achieve a seamless end-to-end workflow—from product creation to auction appearance—the following targeted changes are required:

### Phase 1: Core Catalog Support for Partner Products & Dealer Pre-filtering
1. **Database Model Enhancement (`models/product.py`):**
   - Add `partner_id = Column(Integer, ForeignKey("partners.id"), nullable=True, index=True)` to `Product`.
   - Make `dealer_id` nullable (`nullable=True`) so Partner Admin can own products directly without spoofing Dealer #1.
   - Add check constraint: either `dealer_id IS NOT NULL` or `partner_id IS NOT NULL`.
2. **Product Creation API Update (`routers/products.py`):**
   - Allow Partner Admin (`current_user.partner_id`) to create products under their partner identity.
   - Auto-set `is_approved = True` for Partner Admin products, while keeping Dealer products subject to approval.
3. **Frontend Product Selector Fix (`components/dealer/ProductSelectorModal.tsx`):**
   - Accept creator role and ID as props (`creatorRole`, `creatorId`).
   - If creator is Dealer: filter search by `dealer_id == currentDealerId`.
   - If creator is Partner: filter search by `partner_id == currentPartnerId`.
   - Pre-filter out unapproved products (`is_approved == True`).

### Phase 2: Product Creation Initial Stock & Hub Association
1. **Product Creation Inventory Option (`routers/products.py` & `schemas/product.py`):**
   - Allow optional `initial_stock: int` and `hub_id: int` during product creation.
   - If provided, automatically create `ProductInventory` row and log `StockMovement(RESTOCK)`.
2. **Auction Form Pre-flight Stock Indicator (`screens/dealer/CreatorAuctionFormScreen.tsx`):**
   - When a product is selected in `ProductSelectorModal`, display real-time physical stock and uncommitted available stock directly below the product name.
   - Show inline warning if `available_stock < totalQty`.

### Phase 3: Resolution of Financial Production Blockers
1. **Razorpay Gateway Refund Integration (`services/razorpay_service.py` & `auction_service.py`):**
   - Add `initiate_refund(payment_id, amount_paise)` to `RazorpayService`.
   - In `close_auction`, invoke real gateway refunds for all losing bidders with `deposit_status == PAID`.
2. **Two-Step Balance Payment for Winner Conversion:**
   - Step 1: `POST /auctions/winners/{id}/balance-payment-intent` creates Razorpay order for `balance_payable`.
   - Step 2: `POST /auctions/winners/{id}/convert-to-order` demands `razorpay_payment_id`, `razorpay_order_id`, and `razorpay_signature`, verifying HMAC before updating payment status and generating the physical fulfillment order.

---

## 10. Required Acceptance Tests

| Test ID | Test Scope | Verification Condition |
|---|---|---|
| **TEST-P1-01** | Partner Product Creation | Partner Admin creates product; saved in `products` with `partner_id` and `is_approved=True`. |
| **TEST-P1-02** | Partner Auction Selection | Partner opens auction form; newly created partner product appears in `ProductSelectorModal` and can be picked. |
| **TEST-P1-03** | Dealer Product Isolation | Dealer opens auction form; only dealer's own approved products appear in selector. Other dealers' products are excluded. |
| **TEST-P1-04** | Inventory Pre-flight Gate | Attempting to create auction with quantity exceeding uncommitted stock returns clear `HTTP 400` error message with available vs requested count. |
| **TEST-P1-05** | Schedule & Visibility | Newly created auction is `SCHEDULED` and hidden from bidders. Once published, appears in eligible directory. |
| **TEST-P1-06** | Dealer Hub Registration | Dealer registers for Type A auction; requires Hub selection; calculates deposit + 18% GST. |
| **TEST-P1-07** | Customer Business Registration | Customer registers for Type B with `BUSINESS`; validates business profile and saved address; verifies deposit payment. |
| **TEST-P1-08** | Dynamic Allocation & Privacy | Multiple bidders submit bids; greedy allocation updates allocations; public live state preserves participant anonymity. |
