# APPLICATION END-TO-END WORKFLOW MAP & DISCOVERY

> **Document Version:** 1.0.0  
> **Status:** Production Reference / E2E Automation Blueprint  
> **Target Applications:**  
> - **Backend API:** `C:\Users\vidhy\OneDrive\Documents\project\freelance\Ecom_Backend_API` (FastAPI / PostgreSQL / SQLAlchemy Async)  
> - **Frontend App:** `C:\Users\vidhy\OneDrive\Documents\project\freelance\Ecom_Frontend_App` (React Native / Expo / React Navigation)  
> **Purpose:** Authoritative single-source-of-truth mapping all positive business workflows, role permissions, API endpoints, state transitions, prerequisites, and future Playwright E2E test scenarios.

---

## 1. Application Overview

The **OnlineshopApp (Myntra/Multi-Vendor Enterprise E-Commerce Platform)** is a comprehensive, multi-tenant, multi-role e-commerce ecosystem designed to handle customer shopping, dealer multi-vendor operations, hub-and-spoke fulfillment, dedicated delivery logistics, partner helpdesk/backoffice support ticketing, financial settlements with GST/TDS compliance, and tiered administrative governance.

### Architectural Core Pillars:
1. **Multi-Role Separation:** Strict separation between Customer users (`customer_users` table with passwordless OTP auth) and Internal Staff/Partners/Dealers (`users` table with bcrypt hash and lockout policies).
2. **Dynamic 3-Level Category & Specification Engine:** Recursive category hierarchy (Root $\to$ Subcategory $\to$ Child Category) with dynamically inherited attributes, specification groups, and variant keys.
3. **Multi-Vendor Product Lifecycle & Approval Pipeline:** Dealers draft and submit products with HSN tax rules, return policies, and stock; Platform Admins/Partners review, approve, or reject with audit trails before customer visibility.
4. **Order Management & Granular Item-Level Fulfillment:** Orders contain multiple line items that can be fulfilled independently through direct dealer riders, centralized delivery hubs, or third-party logistics partners.
5. **Contextual Helpdesk & SLA Support Escalation:** Customer-facing ticket system with contextual awareness of orders/items, tiered routing (Helpdesk L1 $\to$ Backoffice L2 $\to$ Department Specialists: Finance, Logistics, Tech), and automatic background SLA timers.
6. **Financial Slabs, Settlements & Compliance:** Automated fee calculations (Marketplace fees, Marketing fees, Logistics slabs, TDS deductions under Section 194O, and GST IGST/CGST/SGST breakdowns) with multi-stage settlement generation and payout tracking.

---

## 2. Role Matrix

The application defines 28 distinct roles in `models/user.py` and `models/customer_user.py`, organized across 7 major operational divisions:

| Role Name | Backend Identifier (`UserRole`) | Login Screen | Landing / Dashboard | Major Accessible Modules | Main Purpose / Operational Boundary |
|---|---|---|---|---|---|
| **Customer** | `customer` (`CustomerUser`) | `LoginScreen` (`/login`) | `HomeScreen` / `UserTabNavigator` | Catalog, Search, Product Detail, Cart, Buy Now, Checkout, Address Book, Order History, Returns/Exchanges, Wallet, Spin & Win, Referral, Contextual Support Tickets | Public consumer shopping, ordering, order tracking, and post-order service |
| **Super Admin** | `super_admin` | `AdminLoginScreen` (`/admin/login`) | `AdminDashboardScreen` (`/admin/dashboard`) | Partner Org Management, Global Categories & Attributes, Global Brands, Admin User Management, Tax/TDS/Billing Slab Config, Reward Settings, Global Reports | Complete platform tenancy oversight, licensing, master catalog, and tax/fee governance |
| **Platform Admin** | `admin` | `AdminLoginScreen` (`/admin/login`) | `AdminDashboardScreen` (`/admin/dashboard`) | Dealer Approvals, Product Approvals, Catalog Management, B2B Auctions, Support Queues, Logistics Center, Settlements & Financial Analytics | General platform operations, seller onboarding, product moderation, and financial cycle review |
| **Dealer / Owner** | `dealer` | `DealerLoginScreen` (`/dealer/login`) | `DealerDashboardScreen` (`/dealer/dashboard`) | Product Catalog, Stock Management, Order Processing, Rider Dispatch, Hub Network, POS / Showrooms, Remittance Balances, Settlements, Pincode Delivery Rules, Team Mgmt | Primary vendor owner managing products, fulfillment, financials, hubs, and store operations |
| **Dealer Manager** | `dealer_manager` | `DealerLoginScreen` (`/dealer/login`) | `DealerDashboardScreen` (`/dealer/dashboard`) | Same as Dealer (excluding bank account/payout changes) | Operations manager running day-to-day store orders, stock, and staff |
| **Dealer Inventory Mgr** | `dealer_inventory` | `DealerLoginScreen` (`/dealer/login`) | `DealerStockScreen` (`/dealer/stock`) | Product Inventory Control, Stock Additions, Low Stock Alerts | Inventory management and restocking across warehouses |
| **Dealer Orders Mgr** | `dealer_orders` | `DealerLoginScreen` (`/dealer/login`) | `DealerOrdersScreen` (`/dealer/orders`) | Order Status Transitions, Packing, Return Approvals, Rider Assignment | Order fulfillment and dispatch operations |
| **Dealer Finance Mgr** | `dealer_finance` | `DealerLoginScreen` (`/dealer/login`) | `DealerFinancialsScreen` (`/dealer/financials`) | Settlements, Remittances, Wallet, Tax Filings, Invoices | Dealer revenue tracking, tax compliance, and settlement verification |
| **Delivery Hub Manager** | `hub` / `hub_manager` | `HubLoginScreen` (`/hub/login`) | `HubDashboardScreen` (`/hub/dashboard`) | Hub Item Inwarding, Hub Inventory, Rider Assignment, Hub Team, Dispatch | Managing regional fulfillment hub operations and rider fleets |
| **Hub Staff / Dispatcher** | `hub_staff` / `hub_dispatcher` | `HubLoginScreen` (`/hub/login`) | `DealerHubOrdersScreen` (`/hub/orders`) | Order Item Scanning, Out-for-delivery status, Rider Handoff | Executing physical item movements and rider task handoffs |
| **Hub Returns Staff** | `hub_returns` | `HubLoginScreen` (`/hub/login`) | `DealerHubOrdersScreen` (`/hub/orders`) | Inbound Return Inspection, Stock Restock Verification | Processing returned parcels and exchange pickups |
| **Delivery Rider** | `rider` / `delivery_partner` | `RiderLoginScreen` (`/rider/login`) | `RiderDashboardScreen` (`/rider/dashboard`) | Assigned Tasks, Navigation, Delivery Proof, Cash/UPI Collection, Return Pickups, Rider Earnings | On-ground last-mile package delivery, COD collection, and return pickup |
| **Logistics Admin** | `logistics_admin` | `LogisticsLoginScreen` (`/logistics/login`) | `LogisticsDashboardScreen` (`/logistics/dashboard`) | 3PL Partner Management, Rider Fleet, Order Allocations, COD Cash Remittance, Payouts | Managing dedicated 3PL courier partnerships and logistics remittances |
| **Logistics Manager** | `logistics_manager` | `LogisticsLoginScreen` (`/logistics/login`) | `LogisticsDashboardScreen` (`/logistics/dashboard`) | Rider Management, Delivery Tracking, Order Assignments | Logistics operations and driver dispatch |
| **Showroom Manager** | `showroom_manager` | `ShowroomLoginScreen` (`/showroom/login`) | `ShowroomDashboardScreen` (`/showroom/dashboard`) | POS Billing, Store Inventory, In-store Customer Purchases, Stock Transfers | Physical showroom outlet sales, in-person checkout, and stock intake |
| **Showroom Staff** | `showroom_staff` | `ShowroomLoginScreen` (`/showroom/login`) | `ShowroomSalesScreen` (`/showroom/sales`) | POS Billing Terminal, Customer Lookup | Point-of-sale invoice generation and customer checkout |
| **Partner Helpdesk Op** | `partner_helpdesk_operator` | `AdminLoginScreen` (`/admin/login`) | `HelpdeskQueueScreen` (`/admin/helpdesk`) | My Assigned Support Queue, Customer Messaging, Ticket Status Change, L2 Escalation | Tier-1 support agent triaging customer queries and complaints |
| **Partner Helpdesk Sup** | `partner_helpdesk_supervisor` | `AdminLoginScreen` (`/admin/login`) | `HelpdeskQueueScreen` (`/admin/helpdesk`) | Team Queue, Bulk Ticket Assignment, SLA Breach Monitoring, Supervisor Actions | Helpdesk lead overseeing operator performance and SLA adherence |
| **Partner Helpdesk Mgr** | `partner_helpdesk_manager` | `AdminLoginScreen` (`/admin/login`) | `HelpdeskQueueScreen` (`/admin/helpdesk`) | Global Helpdesk Queue, Escalation Routing, Performance Metrics | Department head overseeing customer care quality and escalation chains |
| **Partner Backoffice** | `partner_backoffice` | `AdminLoginScreen` (`/admin/login`) | `BackofficeQueueScreen` (`/admin/backoffice`) | Escalated Complaints Queue, Specialist Re-assignment, Investigation Notes | Tier-2 backoffice resolving complex complaints requiring dealer/logistics intervention |
| **Finance Specialist** | `partner_finance_specialist` | `AdminLoginScreen` (`/admin/login`) | `BackofficeQueueScreen` (`/admin/backoffice`) | Finance Complaints Queue, Settlement Cycles, TDS Config, Billing Slabs, Dealer Remittances | Financial specialist resolving refund/settlement disputes and tax configuration |
| **Logistics Specialist** | `partner_logistics_specialist` | `AdminLoginScreen` (`/admin/login`) | `BackofficeQueueScreen` (`/admin/backoffice`) | Logistics Complaints Queue, Logistics Center, Lost in Transit Investigation | Specialist handling courier delays, transit damage, and lost shipments |
| **Tech Support** | `partner_tech_support` | `AdminLoginScreen` (`/admin/login`) | `BackofficeQueueScreen` (`/admin/backoffice`) | Technology Complaints Queue, System Bug Tickets, Payment Gateway Integration Issues | Technical diagnostics and resolving app/portal errors |
| **Catalog Manager** | `partner_catalog_manager` | `AdminLoginScreen` (`/admin/login`) | `AdminProductApprovalsScreen` | Product Approvals, Category Mapping, Brand Approvals, Image Compliance | Reviewing dealer-submitted catalog items against platform quality standards |

---

## 3. Authentication Workflows

```mermaid
flowchart TD
    subgraph CustomerAuth[Customer OTP Auth]
        C1[Enter Phone/Email] --> C2[POST /api/v1/auth/customer/login-request]
        C2 --> C3[Receive 6-digit OTP]
        C3 --> C4[POST /api/v1/auth/customer/login-verify]
        C4 --> C5[JWT Token sub=phone, is_customer=true]
        C5 --> C6[Home / UserTabNavigator]
    end

    subgraph StaffAuth[Staff / Dealer / Admin Password Auth]
        S1[Enter Email & Password] --> S2[POST /api/v1/auth/login]
        S2 --> S3{Check Lockout & Password}
        S3 -- Valid --> S4[JWT Token role=UserRole, is_customer=false]
        S3 -- 3 Fails --> S5[Lock Account for 1 min]
        S4 --> S6[Role-Based Portal Navigator]
    end
```

### 3.1 Customer Authentication

#### 3.1.1 Customer Registration (Happy Path)
1. **START $\to$ Screen:** `RegisterScreen.tsx` (`/invite` or `/register`).
2. **User Action:** Customer inputs 10-digit mobile number (`identifier`) and taps "Get OTP".
3. **API Call:** `POST /api/v1/auth/customer/register-request` with body `{"identifier": "9876543210"}`.
4. **Backend Logic & DB:** Checks `customer_users` table. If active customer exists $\to$ error; otherwise creates/updates record with `is_active=False`, generates 6-digit random code, saves `otp_code` and resets `otp_attempts=0`.
5. **Response:** `{"message": "OTP sent successfully", "temp_otp": "123456"}`.
6. **Next Screen:** OTP & Profile inputs reveal on `RegisterScreen`.
7. **User Action:** Customer inputs Full Name (`full_name`) and OTP Code (`123456`), then taps "Verify & Register".
8. **API Call:** `POST /api/v1/auth/customer/register-verify` with body `{"identifier": "9876543210", "otp": "123456", "full_name": "John Doe"}`.
9. **Backend Logic & DB:** Verifies OTP code, validates name length (>2 chars), updates `customer_users` with `full_name`, sets `is_active=True`, clears `otp_code`. Auto-generates `CustomerReferralProfile` with unique code and creates a `Wallet` entry (`services/wallet_service.py`).
10. **Response:** Returns `Token` schema with `access_token`, `token_type: "bearer"`, and customer user details.
11. **Frontend State Change:** `useAuthStore.setToken()` stores token in `AsyncStorage` / `localStorage`, sets `user` state, and initializes `fetchCart()`.
12. **Next Screen / Final Outcome:** Redirects to `HomeScreen` (`Main` stack).

#### 3.1.2 Customer Login (Happy Path)
1. **START $\to$ Screen:** `LoginScreen.tsx` (`/login`).
2. **User Action:** Customer enters 10-digit mobile number or email and taps "Send OTP".
3. **API Call:** `POST /api/v1/auth/customer/login-request` with body `{"identifier": "9876543210"}`.
4. **Backend Logic & DB:** Queries `customer_users`. Checks `is_active == True`. Generates random 6-digit OTP, stores `otp_code`, sends SMS/Email.
5. **Response:** `{"message": "OTP sent successfully", "temp_otp": "123456"}`.
6. **Next Screen:** OTP input box appears on `LoginScreen`.
7. **User Action:** Customer enters OTP (`123456` or actual SMS code) and taps "Verify & Continue".
8. **API Call:** `POST /api/v1/auth/customer/login-verify` with body `{"identifier": "9876543210", "otp": "123456"}`.
9. **Backend Logic & DB:** Validates OTP, resets `otp_attempts=0`, clears `otp_code`, generates JWT with `{"sub": phone, "is_customer": True}`.
10. **Response:** Returns JWT token and Customer profile payload.
11. **Frontend State Change:** Token stored in `authStore`, `isAuthenticated = true`, cart restored from database.
12. **Next Screen / Final Outcome:** `HomeScreen` (`Main` stack).

#### 3.1.3 Customer Logout
1. **START $\to$ Screen:** `ProfileScreen.tsx`.
2. **User Action:** Customer clicks "Logout".
3. **Frontend Action:** Calls `authStore.logout()`, removes stored token and user metadata from storage, clears cart store.
4. **Next Screen:** `HomeScreen` (guest mode) or `LoginScreen`.

---

### 3.2 Staff / Admin / Dealer / Hub / Rider Authentication

#### 3.2.1 Unified Staff Login (Happy Path)
1. **START $\to$ Screen:** `AdminLoginScreen.tsx` / `DealerLoginScreen.tsx` / `HubLoginScreen.tsx` / `RiderLoginScreen.tsx` / `LogisticsLoginScreen.tsx` / `ShowroomLoginScreen.tsx`.
2. **User Action:** User inputs Email/Phone Identifier and Password, then taps "Login".
3. **API Call:** `POST /api/v1/auth/login` with body `{"identifier": "admin@example.com", "password": "securepassword"}`.
4. **Backend Logic & DB:**
   - Queries `users` table with eager loading of `dealer`, `dealer.partner`, and `partner` relations.
   - Checks `is_account_locked(user.locked_until)`: if locked, raises `403 Forbidden`.
   - Verifies password using `verify_password(password, user.password_hash)`. If mismatch, increments `failed_login_attempts`. On 3rd failure, sets `locked_until = now + 1 min`.
   - On success: resets `failed_login_attempts=0`, `locked_until=None`.
   - Verifies user status (`is_active=True`), dealer status (`is_active=True`, `is_deleted=False`), and partner status (`is_active=True`).
   - Generates JWT token with `{"sub": email, "role": user.role.value, "is_customer": False}`.
5. **Response:** `{"access_token": "<jwt>", "token_type": "bearer", "user": { ... }}`.
6. **Frontend State Change:** `authStore` sets `token` and `user`. `AppNavigator.tsx` inspects `user.role` and determines initial stack.
7. **Post-Login Role Destinations:**
   - `super_admin` / `admin` $\to$ `AdminStack` (`AdminDashboardScreen`)
   - `partner_helpdesk_operator` / `partner_helpdesk_supervisor` / `partner_helpdesk_manager` $\to$ `AdminStack` (`HelpdeskQueueScreen`)
   - `partner_backoffice` / `partner_finance_specialist` / `partner_logistics_specialist` / `partner_tech_support` $\to$ `AdminStack` (`BackofficeQueueScreen`)
   - `dealer` / `dealer_manager` / `dealer_inventory` / `dealer_orders` / `dealer_finance` $\to$ `DealerStack` (`DealerDashboardScreen` if verified, else `DealerProfileUpdateScreen`)
   - `hub` / `hub_manager` / `hub_staff` / `hub_dispatcher` / `hub_returns` $\to$ `HubStack` (`HubDashboardScreen`)
   - `logistics_admin` / `logistics_manager` $\to$ `LogisticsStack` (`LogisticsDashboardScreen`)
   - `rider` / `delivery_partner` $\to$ `RiderStack` (`RiderDashboardScreen`)
   - `showroom_manager` / `showroom_staff` $\to$ `ShowroomStack` (`ShowroomDashboardScreen`)

---

### 3.3 Dealer Self-Registration Flow

```mermaid
flowchart TD
    D1[Dealer Signup Screen] --> D2[POST /api/v1/auth/send-otp]
    D2 --> D3[POST /api/v1/auth/verify-otp]
    D3 --> D4[POST /api/v1/auth/dealer-register]
    D4 --> D5[Create Dealer Record profile_status=draft, is_approved=false]
    D5 --> D6[Auto-create Default Warehouse Hub]
    D6 --> D7[Dealer Logs in -> DealerProfileUpdateScreen]
    D7 --> D8[PUT /api/v1/dealers/me/complete-profile]
    D8 --> D9[profile_status=pending -> Awaiting Admin Approval]
```

1. **Step 1 — Send OTP:** Screen `DealerSignupScreen.tsx` $\to$ User enters Email/Phone $\to$ `POST /api/v1/auth/send-otp` $\to$ Pending `UserModel` created with `role=DEALER, is_active=False, otp_code=...`.
2. **Step 2 — Verify OTP:** User enters OTP $\to$ `POST /api/v1/auth/verify-otp` $\to$ `otp_code` cleared.
3. **Step 3 — Register Dealer Details:** User enters Business Name, Owner Name, Phone, Password, GST, PAN $\to$ `POST /api/v1/auth/dealer-register` $\to$ Backend updates `users` record with hashed password, creates `dealers` record with `profile_status='draft', access_status='pending', is_approved=False`, and auto-creates a primary warehouse in `delivery_hubs`.
4. **Step 4 — Profile Completion:** Dealer logs in $\to$ Navigated to `DealerProfileUpdateScreen` $\to$ Submits address, city, state, bank details, and business proof documents $\to$ `PUT /api/v1/dealers/me/complete-profile` $\to$ DB updates `profile_status='pending'` $\to$ Navigated to `DealerPendingApprovalScreen`.

---

## 4. Customer End-to-End Workflows

```mermaid
flowchart LR
    Home[HomeScreen] --> Catalog[Category / Search]
    Catalog --> Product[ProductDetailScreen]
    Product --> Cart[CartScreen / Buy Now]
    Cart --> Checkout[CheckoutScreen]
    Checkout --> Pay[MockPay / COD]
    Pay --> Success[OrderSuccessScreen]
    Success --> Orders[OrdersScreen]
    Orders --> Return[Return / Exchange / Support]
```

### 4.1 Product Discovery Pathways

The application implements 4 distinct positive paths for a customer to discover products:

#### Path A: Home $\to$ Category Tree $\to$ Subcategory $\to$ Product Listing $\to$ Product Detail
1. **Home:** `HomeScreen.tsx` calls `GET /api/v1/categories` (filtered to root categories `parent_id=null`).
2. **Select Root Category:** User taps category icon (e.g. "Electronics") $\to$ Navigates to `CategoryScreen.tsx` passing `{ categoryId: 1 }`.
3. **Browse Subcategories:** `CategoryScreen` fetches intermediate subcategories via `GET /api/v1/categories` (e.g. "Audio") and leaf categories (e.g. "Headphones").
4. **Product Listing:** `CategoryScreen` calls `GET /api/v1/categories/{category_id}/products` with filters applied.
5. **Select Product:** Tapping a product card navigates to `ProductDetailScreen.tsx` with `{ productId: UUID }`.

#### Path B: Home $\to$ Search Bar $\to$ Autocomplete $\to$ Search Results $\to$ Product Detail
1. **Home Search Bar:** User taps search icon $\to$ `SearchScreen.tsx`.
2. **Type Search Query:** User types "shoes" $\to$ Triggers `GET /api/v1/products/autocomplete?q=shoes` displaying suggestions.
3. **Submit Search:** User presses enter $\to$ Calls `GET /api/v1/products/search?q=shoes` (backend records query in `search_history`).
4. **Filter & Sort:** User toggles brand, price range, dynamic category attributes, or sort order (`price_asc`, `price_desc`, `rating`, `newest`) $\to$ API recalculates and renders matching cards.
5. **Select Product:** User taps card $\to$ `ProductDetailScreen.tsx`.

#### Path C: Home $\to$ Flash Sales $\to$ Product Detail
1. **Home Banner:** User taps "Flash Sale" banner $\to$ `FlashSaleScreen.tsx`.
2. **Active Sales:** Screen calls `GET /api/v1/flash-sales/active` returning products with special discounted pricing.
3. **Select Product:** Tapping item opens `ProductDetailScreen.tsx`.

#### Path D: Direct Deep Link / Web URL
1. **Direct Navigation:** Web user opens `http://localhost:19006/ProductDetail?productId=<uuid>`.
2. **Deep Link Parsing:** `AppNavigator.tsx` parses query string and navigates directly to `ProductDetailScreen.tsx`.

---

### 4.2 Product Details & Variant Selection
1. **Screen:** `ProductDetailScreen.tsx`.
2. **Data Fetch:** Calls `GET /api/v1/products/{product_id}`.
3. **Backend Response:** Returns full product object with `category`, `brand`, `dealer` (including `estimated_delivery_days` and `delivery_charge`), child `variants`, dynamic `attributes` JSON, and `reviews`.
4. **Interactive Actions:**
   - **Variant Selection:** Selecting a different size/color switches variant attributes and dynamically adjusts `dealer_price`, `selling_price`, and stock availability.
   - **Pincode Delivery Check:** Customer enters delivery pincode $\to$ Validates against dealer's serviceable pincodes.
   - **Wishlist Toggle:** Tapping heart icon triggers `POST /api/v1/wishlist` with `{"product_id": "<uuid>"}` (or `DELETE /api/v1/wishlist/{id}`).

---

### 4.3 Add to Cart & Cart Management
1. **User Action:** Customer selects variant/size and taps "Add to Bag".
2. **API Call:** `POST /api/v1/cart` with body `{"product_id": "<uuid>", "variant_id": "<uuid>", "quantity": 1, "size": "M"}`.
3. **Backend Logic & DB:** Validates customer authentication, verifies product is active and approved, checks dealer is active, reserves stock if configured, creates/updates `cart_items` table.
4. **Frontend State:** Updates `useCartStore` and increments badge count in bottom navigation tab.
5. **Viewing Cart:** User navigates to `CartScreen.tsx` $\to$ Calls `GET /api/v1/cart` $\to$ Renders items grouped by dealer, delivery charges, item pricing, and subtotal.
6. **Quantity Updates:** Tapping `+` / `-` sends `PATCH /api/v1/cart/{item_id}` with updated quantity.
7. **Item Removal:** Swiping or tapping delete sends `DELETE /api/v1/cart/{item_id}`.

---

### 4.4 Checkout, Tax Calculation & Order Placement

The platform supports two distinct purchase flows:

```mermaid
sequenceDiagram
    autonumber
    actor Customer
    participant UI as CheckoutScreen
    participant CartAPI as Cart Router (/orders)
    participant TaxSvc as TaxService & Billing Slabs
    participant DB as PostgreSQL Database
    participant PayAPI as Payments Router

    Customer->>UI: Select Shipping Address & Payment Method (COD / Online)
    UI->>CartAPI: POST /api/v1/orders (address_id, payment_method, coupon_code)
    CartAPI->>DB: Fetch Cart Items & Check Dealer Status
    CartAPI->>TaxSvc: Calculate Item GST (IGST vs CGST+SGST) & Billing Slabs
    CartAPI->>DB: Insert into `orders` and `order_items`
    CartAPI->>DB: Decrement product stock & Clear cart items
    CartAPI-->>UI: Return Order Object [orders]
    alt Online Payment
        UI->>PayAPI: POST /api/v1/payments/process (order_id, MockPay details)
        PayAPI->>DB: Create `payments` (status=SUCCESS)
        PayAPI-->>UI: Payment Confirmed
    end
    UI->>Customer: Navigate to OrderSuccessScreen
```

#### Step-by-Step Checkout Flow:
1. **Screen:** `CheckoutScreen.tsx`.
2. **Address Selection:** User selects existing address from `GET /api/v1/addresses` or adds a new one via `POST /api/v1/addresses`.
3. **Discount / Coupon Application:** Customer enters coupon code $\to$ `POST /api/v1/coupons/validate` $\to$ Calculates discount.
4. **Wallet Balance Deduction:** Customer checks "Use Wallet Balance" $\to$ Deducts available balance from `wallets` table.
5. **Place Order Action:** Customer selects payment method (COD or Online) and taps "Place Order".
6. **API Call:** `POST /api/v1/orders` with body:
   ```json
   {
     "address_id": 12,
     "billing_address_id": 12,
     "payment_method": "COD",
     "coupon_code": "SUMMER10",
     "use_wallet": true,
     "is_buy_now": false
   }
   ```
7. **Backend Processing (`routers/cart.py`):**
   - Eager-loads active cart items and validates product stock and dealer active status.
   - Calculates state-based GST: If buyer state code == seller dealer state code $\to$ CGST + SGST; else IGST.
   - Computes Billing Slab snapshots for historical immutability (`marketplace_customer_charge`, `marketplace_dealer_fee`, `marketing_fee_amount`, `logistics_charge_amount`).
   - Inserts record into `orders` table and individual records in `order_items` table.
   - Deducts product stock in `products` / `product_inventories`.
   - Clears purchased items from `cart_items`.
   - If referral applied, links `referrer_id` and computes referral reward points.
8. **Online Payment Simulation:** If payment method is `card`, `upi`, `net_banking`, or `wallet`, frontend calls `POST /api/v1/payments/process` with transaction payload $\to$ creates `payments` record with `status='success'`.
9. **Outcome:** Navigates to `OrderSuccessScreen.tsx` displaying order number (e.g. `ORD-2026-XXXX`).

---

### 4.5 Post-Order Customer Lifecycle

#### 4.5.1 View Orders & Live Tracking
1. **Screen:** `OrdersScreen.tsx` (`GET /api/v1/orders`).
2. **Order Detail Screen:** `OrderDetailScreen.tsx` (`GET /api/v1/orders/{order_id}`) displaying line items, shipping address, invoice download link (`GET /api/v1/orders/{order_id}/invoice`), and live status timeline (`PENDING` $\to$ `PACKAGING` $\to$ `DISPATCHED` $\to$ `OUT_FOR_DELIVERY` $\to$ `DELIVERED`).

#### 4.5.2 Order Cancellation (Pre-Dispatch)
1. **Action:** Customer taps "Cancel Order" before order is dispatched.
2. **API Call:** `POST /api/v1/orders/{order_id}/cancel` with `{"reason": "Ordered by mistake"}`.
3. **Backend Logic:** Validates order status is cancellable (not yet shipped), updates `orders.status='cancelled'`, restocks inventory, triggers auto-refund to wallet if prepaid.

#### 4.5.3 Return / Exchange Request (Post-Delivery)
1. **Action:** Customer taps "Return Item" or "Exchange Item" on a delivered item within the return window.
2. **API Call:** `POST /api/v1/orders/{order_id}/return` with payload:
   ```json
   {
     "order_item_id": 45,
     "reason": "Size too small",
     "description": "Need one size larger",
     "is_exchange": true,
     "exchange_variant_id": "<uuid>"
   }
   ```
3. **Backend DB:** Creates `order_returns` record with `status='REQUESTED'`.

#### 4.5.4 Contextual Customer Support Ticket
1. **Action:** Customer navigates to `HelpCenterScreen.tsx` or taps "Get Help on this Order" $\to$ `CreateTicketScreen.tsx`.
2. **API Call:** `POST /api/v1/support-tickets/` with body:
   ```json
   {
     "subject": "Delay in delivery",
     "description": "Package has not arrived",
     "ticket_type": "delivery",
     "complaint_reason": "Rider unreachable",
     "order_id": 102,
     "order_item_id": 45
   }
   ```
3. **Backend DB:** Auto-generates ticket number `TKT-XXXXXX`, attaches dealer ID and partner ID from order item, sets `ticket_stage='helpdesk'`, `sla_status='on_track'`, and routes to the assigned partner helpdesk queue.

---

### 4.6 Loyalty, Gamification & Rewards

1. **Spin & Win Wheel:** `SpinWheelScreen.tsx` $\to$ User spins wheel $\to$ `POST /api/v1/rewards/spin` $\to$ Rewards cash/points to customer wallet.
2. **Referral Program:** `ReferralScreen.tsx` $\to$ Customer shares referral code $\to$ New user signs up $\to$ Both receive bonus wallet credits upon first order completion.
3. **Customer Wallet:** `CustomerWalletScreen.tsx` $\to$ Fetches real-time balance and transaction history via `GET /api/v1/rewards/wallet`.

---

## 5. Dealer End-to-End Workflows

```mermaid
flowchart TD
    D_Login[Dealer Login] --> D_Dash[DealerDashboardScreen]
    D_Dash --> D_Prod[Product Management]
    D_Prod --> D_Add[Add Product Form]
    D_Add --> D_Cat[Select 3-Level Category & Dynamic Attributes]
    D_Cat --> D_Tax[Enter HSN, Tax Rule, Pricing]
    D_Tax --> D_Submit[POST /api/v1/products]
    D_Submit --> D_Pending[Product status: is_approved=False]
    D_Pending --> D_Review[Admin Reviews & Approves]
    D_Review --> D_Live[Product Live on Customer App]
    D_Live --> D_Order[Receive Order in DealerOrdersScreen]
    D_Order --> D_Pack[Mark Packaging / Packed]
    D_Pack --> D_Dispatch[Assign Rider / Hub / Logistics]
    D_Dispatch --> D_Complete[Delivery & Settlement Cycle]
```

### 5.1 Dealer Product Creation Flow (Full Data Flow Trace)

1. **Entry Screen:** `AddProductScreen.tsx` (`/dealer/add-product`).
2. **Category Selection (3-Level Cascade):**
   - Dealer selects Root Category (e.g., "Electronics") $\to$ `GET /api/v1/categories`.
   - Dealer selects Subcategory (e.g., "Audio") $\to$ `GET /api/v1/categories`.
   - Dealer selects Child Category (e.g., "Headphones") $\to$ Eager loads dynamic attributes from `GET /api/v1/categories/{category_id}/attributes`.
3. **Dynamic Attribute Form Rendering:** Frontend renders mandatory input fields (e.g. "Connectivity", "Battery Life", "Driver Size") based on `CategoryAttribute` rules.
4. **Brand Selection:** Dealer selects from `GET /api/v1/brands` or enters custom brand.
5. **Pricing & GST Compliance Input:**
   - Base Price / Dealer Price (`dealer_price`)
   - Selling Price / MRP (`selling_price`, `mrp`)
   - HSN Code (`hsn_code`, e.g., `85183000`)
   - Tax Category / Rule (`tax_category_id`)
6. **Return & Delivery Policies:**
   - Return Window Days (`return_window_days`, e.g., `7`, `14`, `30`)
   - Returnable Toggle (`is_returnable: true/false`)
   - Exchangeable Toggle (`is_exchangeable: true/false`)
   - Estimated Delivery Days override (`estimated_delivery_days`)
7. **Image Upload:** Dealer uploads product photos $\to$ `POST /api/v1/upload/products/{product_id}/upload-image`.
8. **Submit Product API Call:** `POST /api/v1/products` with payload:
   ```json
   {
     "name": "Wireless Noise Cancelling Headphones",
     "description": "High fidelity over-ear headphones",
     "dealer_price": 4500.00,
     "selling_price": 5499.00,
     "mrp": 7999.00,
     "category_id": 1,
     "subcategory_id": 14,
     "brand_id": 5,
     "hsn_code": "85183000",
     "is_returnable": true,
     "return_window_days": 14,
     "is_exchangeable": true,
     "attributes": {
       "Connectivity": "Bluetooth 5.3",
       "Battery Life": "40 Hours",
       "ANC": "Yes"
     },
     "images": ["/uploads/products/hp1.jpg"]
   }
   ```
9. **Backend Logic (`routers/products.py`):**
   - Validates category existence and verifies `subcategory_id` is a valid descendant using recursive CTE hierarchy.
   - Fetches all mandatory attributes for the category and validates presence in `attributes` payload.
   - Automatically binds `dealer_id` from authenticated dealer user.
   - Saves record in `products` with `is_approved = False` and `reject_reasons = []`.
10. **Stock Allocation:** Dealer allocates initial stock to warehouse hub via `POST /api/v1/products/{product_id}/stock`.
11. **Outcome:** Product appears in `DealerProductListScreen.tsx` with badge "Pending Approval".

---

### 5.2 Dealer Product Rejection & Resubmission Lifecycle

1. **Rejection Notification:** Platform Admin rejects product with a reason $\to$ `products.is_approved = False`, `reject_reasons` array updated.
2. **Dealer View:** In `DealerProductListScreen.tsx` / `DealerProductViewScreen.tsx`, product status displays "Rejected" with an expandable banner showing the admin's rejection note (e.g. "HSN code mismatch with audio category").
3. **Dealer Edit:** Dealer taps "Edit Product" $\to$ Updates HSN code and attributes.
4. **Resubmission API Call:** `PUT /api/v1/products/{product_id}` with updated fields.
5. **Backend Logic:** Re-validates mandatory attributes, updates product, preserves audit trail, and resets product for admin moderation.
6. **Outcome:** Product transitions back to "Pending Approval" state.

---

### 5.3 Dealer Order Fulfillment & Dispatch

1. **Incoming Orders Screen:** `DealerOrdersScreen.tsx` (`GET /api/v1/dealers/orders`).
2. **Order Item Status Transitions:**
   - **New Order:** Status is `order_placed` / `confirmed`.
   - **Start Packing:** Dealer taps "Pack Item" $\to$ `PUT /api/v1/dealers/order-items/{item_id}` $\to$ status becomes `packaging`.
   - **Packed Ready:** Dealer completes packaging $\to$ status becomes `packed`.
3. **Dispatch Allocation Pathways:**
   - **Path A — Assign Own Dealer/Hub Rider:** Dealer navigates to `pending-dispatch-items` $\to$ Calls `POST /api/v1/dealers/order-items/{item_id}/assign-rider` with `{"rider_id": 4}` $\to$ item status changes to `dispatched` / `out_for_delivery` $\to$ Rider receives task in Rider app.
   - **Path B — Central Delivery Hub Transfer:** Dealer assigns item to Delivery Hub $\to$ `POST /api/v1/dealers/hubs/assign-items` $\to$ item status becomes `at_hub`.
   - **Path C — 3PL Logistics Partner:** Dealer assigns to 3PL partner $\to$ `POST /api/v1/dealers/me/logistics/{partner_id}`.
4. **Delivery & Completion:** Rider delivers parcel and collects payment $\to$ item status updated to `delivered`.

---

### 5.4 Dealer Finance, Settlements & Invoices

1. **Settlement History:** `DealerSettlementHistoryScreen.tsx` (`GET /api/v1/dealers/settlements`) displays historical settlement cycles, gross sales, platform fee deductions, marketing fees, TDS (Section 194O), and net payout amount.
2. **Settlement PDF Download:** `GET /api/v1/dealers/settlements/{settlement_id}/pdf` generates downloadable GST/TDS tax invoice.
3. **Dealer Remittance Tracking:** `DealerDeliveryPayoutsScreen.tsx` and `DealerDeliveryCollectionsScreen.tsx` track cash collections from COD orders vs online disbursements.

---

## 6. Partner Admin End-to-End Workflows

```mermaid
flowchart TD
    P_Login[Partner / Admin Login] --> P_Dash[AdminDashboardScreen]
    P_Dash --> P_DealerAppr[Dealer Approvals Screen]
    P_Dash --> P_ProdAppr[Product Approvals Screen]
    P_Dash --> P_Helpdesk[Helpdesk Queue Screen]
    P_Dash --> P_Backoffice[Backoffice Escalations Queue]
    P_Dash --> P_Settle[Settlement Cycles Management]
    
    P_ProdAppr --> P_Review[Review Product Details & HSN]
    P_Review -- Approve --> P_ApprAPI[PUT /api/v1/admin/products/id/approve]
    P_Review -- Reject --> P_RejAPI[PUT /api/v1/admin/products/id/reject with reason]
```

### 6.1 Product Moderation & Approval Workflow
1. **Entry Screen:** `AdminProductApprovalsScreen.tsx` (`/admin/product-approvals`).
2. **List Pending Items:** Calls `GET /api/v1/admin/products?is_approved=false` displaying dealer name, submission timestamp, price, HSN, and category.
3. **Detailed Review:** Tapping item opens `AdminProductApprovalDetailScreen.tsx` displaying high-res images, dynamic attributes, HSN code, dealer delivery terms, and return policy.
4. **Decision Actions:**
   - **Approve Product:** Admin taps "Approve" $\to$ `PUT /api/v1/admin/products/{product_id}/approve` $\to$ Backend sets `is_approved = True` $\to$ Product immediately becomes visible in customer search and category catalogs.
   - **Reject Product:** Admin taps "Reject" $\to$ Modal requests mandatory rejection reason (e.g. "Image quality does not meet guidelines") $\to$ `PUT /api/v1/admin/products/{product_id}/reject` with `{"reason": "..."}` $\to$ Backend appends note to `reject_reasons` and notifies dealer.

---

### 6.2 Dealer Onboarding & Approval Workflow
1. **Entry Screen:** `AdminDealerApprovalsScreen.tsx` (`/admin/dealer-approvals`).
2. **Review Pending Registrations:** Calls `GET /api/v1/admin/dealers?status=pending`.
3. **Inspect Documents:** Admin reviews GST certificate, PAN card, Aadhaar proof, bank details, and business address via `DealerDetailsScreen.tsx`.
4. **Actions:**
   - **Approve Dealer:** `PUT /api/v1/admin/dealers/{dealer_id}/approve` $\to$ Sets `is_approved = True`, `access_status = 'active'`.
   - **Reject Dealer:** `PUT /api/v1/admin/dealers/{dealer_id}/reject` with `{"reason": "Invalid GST certificate"}` $\to$ Sets `access_status = 'reject'`.

---

### 6.3 Partner Support Helpdesk & Multi-Tier Escalation

```mermaid
sequenceDiagram
    autonumber
    actor Customer
    participant HD as Helpdesk Operator (L1)
    participant BO as Backoffice Operator (L2)
    participant SP as Finance / Logistics Specialist (L3)
    participant API as Support Tickets API

    Customer->>API: POST /api/v1/support-tickets (Contextual complaint)
    API-->>HD: Enters HelpdeskQueueScreen (Stage: HELPDESK)
    HD->>API: POST /api/v1/support-tickets/{id}/messages (Customer Reply)
    HD->>API: POST /api/v1/support-tickets/{id}/escalate-to-backoffice
    API-->>BO: Enters BackofficeQueueScreen (Stage: BACKOFFICE)
    BO->>API: PATCH /api/v1/support-tickets/{id}/assign (Specialist assignment)
    BO->>API: PATCH /api/v1/support-tickets/{id}/department-action (Action: Refund/Reroute)
    SP->>API: PATCH /api/v1/support-tickets/{id}/status (Status: RESOLVED)
    API-->>Customer: Notification: Ticket Resolved -> Solicits Feedback
```

1. **Helpdesk Queue (L1):** `HelpdeskQueueScreen.tsx` displays incoming customer tickets with real-time SLA badges (`ON_TRACK`, `WARNING`, `BREACHED`). Operators filter by `MINE`, `TEAM`, or `SLA_BREACHES`.
2. **Customer Interaction:** Operators send direct messages via `POST /api/v1/support-tickets/{ticket_id}/messages` or add private internal team notes.
3. **Escalation to Backoffice (L2):** If unresolved at L1, operator clicks "Escalate to Backoffice" $\to$ `POST /api/v1/support-tickets/{ticket_id}/escalate-to-backoffice` $\to$ `ticket_stage` updates to `BACKOFFICE`.
4. **Specialist Department Actions (L3):**
   - Backoffice triages ticket to specific department (`finance`, `logistics`, `technology`).
   - Specialist performs system action via `PATCH /api/v1/support-tickets/{ticket_id}/department-action` (e.g. triggering wallet refund, adjusting settlement hold, or requesting rider redelivery).
5. **Resolution & Customer Feedback:** Specialist marks ticket `RESOLVED` $\to$ Customer receives app notification and submits rating (1-5 stars) and comments via `POST /api/v1/support-tickets/{ticket_id}/feedback`.

---

### 6.4 Settlement Generation, Multi-Level Approval & Payout

1. **Generate Settlement Cycle:** Admin enters period dates $\to$ `POST /api/v1/admin/settlements/generate` (or preview via `POST /api/v1/admin/settlements/preview`).
2. **Calculations & Snapshots:** Backend `services/settlement_calculator.py` aggregates matured order items (delivered past protection window), calculates:
   - Gross Merchandise Value (GMV)
   - Platform Commissions & Billing Slab Fees
   - TDS Deduction under Section 194O (e.g. 0.1% / 1%)
   - Return/Refund adjustments and prior balance offsets
   - Net Payable Amount
3. **Level 1 Approval:** Finance specialist reviews summary $\to$ `POST /api/v1/admin/settlements/{id}/approve` $\to$ status becomes `APPROVED_L1`.
4. **Level 2 (Final) Approval:** Admin / Super Admin reviews $\to$ `POST /api/v1/admin/settlements/{id}/l2-approve` $\to$ status becomes `APPROVED_L2`.
5. **Mark as Paid:** Upon bank NEFT/RTGS transfer $\to$ Admin enters UTR reference $\to$ `POST /api/v1/admin/settlements/{id}/paid` $\to$ status becomes `PAID`, dealer remittance balance credited.

---

## 7. Super Admin End-to-End Workflows

```mermaid
flowchart TD
    SA_Login[Super Admin Login] --> SA_Dash[AdminDashboardScreen]
    SA_Dash --> SA_Partners[ManagePartnersScreen]
    SA_Dash --> SA_Cats[ManageCategoriesScreen]
    SA_Dash --> SA_Brands[ManageBrandsScreen]
    SA_Dash --> SA_Tax[TaxSettingsScreen]
    SA_Dash --> SA_TDS[AdminTDSConfigScreen]
    SA_Dash --> SA_Billing[AdminBillingConfigScreen]
    SA_Dash --> SA_Users[ManageUsersScreen]
    SA_Dash --> SA_Rewards[AdminRewardSettingsScreen]
```

### 7.1 Platform Partner Organization Management
1. **Entry Screen:** `ManagePartnersScreen.tsx` (`/admin/partners`).
2. **List Partners:** Calls `GET /api/v1/superadmin/partners/` returning active partner organizations, licensing keys, plan types (`Basic`, `Professional`, `Enterprise`), and dealer quotas.
3. **Create New Partner:**
   - Super Admin taps "Add Partner" $\to$ Enters Partner Name, Support Email, Phone, Address, License Key, Plan Type, Valid Until Date, and Max Dealers Limit.
   - API Call: `POST /api/v1/superadmin/partners/` with `PartnerCreate` schema.
4. **Edit / Deactivate Partner:** `PUT /api/v1/superadmin/partners/{partner_id}` or `DELETE /api/v1/superadmin/partners/{partner_id}` (soft-deactivates if dealers are linked).

---

### 7.2 Master Category Hierarchy & Attribute Engine

1. **Entry Screen:** `ManageCategoriesScreen.tsx` (`/admin/categories`).
2. **Create Root Category:** Super Admin creates "Electronics" with `parent_id = null`.
3. **Create Nested Subcategories:** Super Admin creates "Audio" with `parent_id = 1` (Electronics), and "Headphones" with `parent_id = 12` (Audio).
4. **Attach Dynamic Specification Attributes:**
   - Super Admin selects "Headphones" $\to$ Clicks "Add Attribute" $\to$ Defines attribute name (e.g. "Driver Size"), data type (`string`/`number`), mandatory flag (`is_mandatory: true`), and variant key flag (`is_variant_key: false`).
   - API Call: `POST /api/v1/categories/{category_id}/attributes`.
5. **Impact on Entire Platform:**
   - Immediately enforced on Dealer product creation forms for all descendant categories.
   - Instantly populated on Customer filter sidebars and product specification tables.

---

### 7.3 Master Brand Management

1. **Entry Screen:** `ManageBrandsScreen.tsx` (`/admin/brands`).
2. **Create Brand:** `POST /api/v1/brands` with Name, Logo URL, Description.
3. **Activate / Deactivate Brand:** `PUT /api/v1/brands/{brand_id}` toggling `is_active`. Deactivating hides brand from customer filter chips while preserving historical orders.

---

### 7.4 Global Tax, TDS & Billing Configurations

1. **Tax Rules:** `TaxSettingsScreen.tsx` manages GST slabs (0%, 5%, 12%, 18%, 28%) and HSN category mappings.
2. **TDS Configurations:** `AdminTDSConfigScreen.tsx` (`routers/tds.py`) sets Section 194O withholding rates, PAN valid vs invalid surcharge rates, and financial year thresholds.
3. **Billing Slab Configurations:** `AdminBillingConfigScreen.tsx` (`routers/billing_slabs.py`) manages tiered marketplace commission percentages, fixed closing fees, and logistics weight-slab pricing.

---

## 8. Product & Catalog Workflows

### 8.1 Multi-Level Category Hierarchy Architecture

```
[Level 1: Root Category]        Electronics (ID: 1, parent_id: null)
                                   │
[Level 2: Subcategory]             ├── Audio (ID: 12, parent_id: 1)
                                   │     │
[Level 3: Leaf Category]           │     └── Headphones (ID: 45, parent_id: 12)
                                   │           └── Products attached here
[Level 2: Subcategory]             └── Computers (ID: 13, parent_id: 1)
                                         └── Laptops (ID: 46, parent_id: 13)
```

#### Hierarchy Traversal & Validation Rules:
1. **Recursive CTE Descendant Resolution:** When querying products for a root or intermediate category, the backend executes a recursive CTE query (`get_category_descendant_ids`) collecting all descendant IDs down to the leaf nodes.
2. **Inherited Mandatory Attributes:** Leaf categories inherit mandatory attributes defined on any ancestor category or linked specification group.
3. **Customer Navigation Consistency:** If a customer selects "Electronics", products from "Headphones" and "Laptops" are both included. If a customer drills down to "Audio" $\to$ "Headphones", the listing narrows strictly to headphone items.

---

## 9. Product Approval Lifecycle

```mermaid
stateDiagram-v2
    [*] --> Draft: Dealer initiates product creation
    Draft --> PendingApproval: Dealer submits product (is_approved=False)
    PendingApproval --> Approved: Admin / Partner approves
    Approved --> LiveCustomerCatalog: Product is visible in search/store
    PendingApproval --> Rejected: Admin rejects with reason note
    Rejected --> Draft: Dealer views reason & edits product
    LiveCustomerCatalog --> Deactivated: Dealer/Admin toggles inactive
    Deactivated --> LiveCustomerCatalog: Dealer/Admin reactivates
```

| Lifecycle State | `is_approved` | `is_deleted` | `is_active` | Customer Visibility | Dealer Action Available | Admin Action Available |
|---|---|---|---|---|---|---|
| **Pending Approval** | `False` | `False` | `True` | Hidden | View, Edit, Allocate Stock | Approve, Reject (with reason) |
| **Approved / Live** | `True` | `False` | `True` | Fully Visible & Searchable | Edit, Stock Adjust, Deactivate | Deactivate, Edit, Feature |
| **Rejected** | `False` | `False` | `True` | Hidden | View Reason, Edit & Resubmit | Review Resubmission |
| **Deactivated / Inactive** | `True`/`False` | `False` | `False` | Hidden | Reactivate | Reactivate |
| **Soft Deleted** | `False` | `True` | `False` | Hidden | None (Historical orders preserved) | None |

---

## 10. Profile & Account Workflows

### 10.1 Profile Management Matrix

| Role | View Profile | Edit Profile | Change Password | Deactivate / Delete Account | Reactivate Account |
|---|---|---|---|---|---|
| **Customer** | `ProfileScreen` (`GET /api/v1/auth/me`) | `EditProfileScreen` (`PATCH /api/v1/auth/me`) | N/A (Passwordless OTP) | `POST /api/v1/auth/delete-account` | `POST /api/v1/auth/verify-reactivation` |
| **Dealer** | `StoreProfileScreen` / `DealerProfileUpdateScreen` | `StoreProfileScreen` (`PUT /api/v1/dealers/{id}`) | `VerifyDealerOTPScreen` $\to$ `SetDealerPasswordScreen` | Inactive Toggle (`PUT /dealers/{id}/toggle-active`) | Admin Reactivation |
| **Partner / Staff**| `AdminDashboardScreen` (`GET /api/v1/auth/me`) | `ManageUserFormScreen` (`PATCH /api/v1/admin/users/{id}`) | Admin User Password Reset | Soft Delete (`DELETE /api/v1/admin/users/{id}`) | Admin Reactivation |
| **Delivery Rider** | `RiderProfileScreen` (`GET /api/v1/riders/me`) | `RiderProfileScreen` (`PUT /api/v1/riders/me`) | Admin / Password reset | Deactivate profile | Admin Reactivation |
| **Super Admin** | `AdminDashboardScreen` | `ManageAdminUserFormScreen` | Admin Password Reset | Permanent governance | Master recovery |

---

## 11. Cross-Role Workflows

### 11.1 Workflow CR-01: End-to-End Product Listing to Customer Purchase to Dealer Fulfillment

```mermaid
sequenceDiagram
    autonumber
    actor Dealer
    actor Admin
    actor Customer
    actor Rider

    Dealer->>Admin: Creates product (POST /api/v1/products) [Status: Pending]
    Admin->>Dealer: Approves product (PUT /api/v1/admin/products/id/approve)
    Customer->>Customer: Discovers product & places order (POST /api/v1/orders)
    Dealer->>Dealer: Views order in DealerOrdersScreen & packs item
    Dealer->>Rider: Assigns item to Rider (POST /api/v1/dealers/order-items/id/assign-rider)
    Rider->>Customer: Delivers parcel & collects payment (PUT /api/v1/riders/tasks/id/status)
    Customer->>Admin: Order marked DELIVERED -> Triggers protection window timer
```

---

### 11.2 Workflow CR-02: Product Rejection, Revision and Resubmission

```mermaid
sequenceDiagram
    autonumber
    actor Dealer
    actor Admin

    Dealer->>Admin: Submits new product with invalid HSN
    Admin->>Dealer: Rejects product with reason: "Invalid HSN code for category"
    Dealer->>Dealer: Opens DealerProductListScreen -> views rejection note
    Dealer->>Dealer: Updates product with correct HSN code
    Dealer->>Admin: Resubmits product (PUT /api/v1/products/id)
    Admin->>Dealer: Re-reviews updated details & Approves product
```

---

### 11.3 Workflow CR-03: Post-Delivery Return, Pickup, Inspection and Refund

```mermaid
sequenceDiagram
    autonumber
    actor Customer
    actor Dealer
    actor Rider
    actor FinanceAdmin

    Customer->>Dealer: Submits return request (POST /api/v1/orders/id/return)
    Dealer->>Rider: Approves return & assigns pickup rider
    Rider->>Customer: Picks up return parcel & verifies condition
    Rider->>Dealer: Delivers return parcel to Dealer Warehouse
    Dealer->>FinanceAdmin: Confirms receipt & restocks inventory
    FinanceAdmin->>Customer: Processes refund to Customer Wallet (PUT /admin/returns/id/process-refund)
```

---

## 12. Navigation Map

### 12.1 Customer Portal Navigation Map
```
App Root
└── UserTabNavigator
    ├── Home (HomeScreen)
    │   ├── CategoryScreen (Category Drilldown)
    │   ├── SearchScreen (Autocomplete, Filter Modal, Sort Bar)
    │   ├── ProductDetailScreen (Variants, Reviews, Delivery Check)
    │   │   ├── CartScreen (Bag)
    │   │   └── CheckoutScreen (Address Selector, Coupoun, Payment Method)
    │   │       └── OrderSuccessScreen
    │   └── FlashSaleScreen
    ├── Bill Pay (BillPaymentScreen)
    ├── Rewards (SpinWheelScreen, RewardLeaderboardScreen)
    ├── Orders (OrdersScreen)
    │   └── OrderDetailScreen
    │       ├── Order Tracking Timeline
    │       ├── Download Invoice PDF
    │       ├── Cancel Order Dialog
    │       ├── Return / Exchange Request Form
    │       └── Create Contextual Support Ticket
    ├── Profile (ProfileScreen)
    │   ├── EditProfileScreen
    │   ├── AddressesScreen (Add / Edit / Set Default)
    │   ├── CustomerWalletScreen (Wallet Balance & Rewards)
    │   ├── ReferralScreen (Referral Code & Stats)
    │   ├── SavedCardsScreen
    │   ├── HelpCenterScreen
    │   │   ├── SupportTicketsScreen (My Tickets List)
    │   │   ├── CreateTicketScreen
    │   │   └── TicketDetailScreen (Customer Chat & Feedback)
    │   └── Logout
    └── Auctions (CustomerAuctionsScreen -> CustomerAuctionDetailScreen)
```

### 12.2 Dealer Portal Navigation Map
```
DealerStack
├── DealerDashboardScreen (KPI Metrics, Revenue, Pending Orders)
├── Product Management
│   ├── DealerProductListScreen (Status Badges, Filter, Search)
│   ├── AddProductScreen (3-Level Category, Dynamic Attrs, HSN, Pricing)
│   ├── DealerProductViewScreen (Product Specs, Rejection Banner)
│   └── DealerStockScreen (Stock Adjustments, Hub Allocations)
├── Order Management
│   ├── DealerOrdersScreen (New Orders, Packaging, Packed, Dispatched)
│   ├── DealerOrderDetailScreen (Item Actions, Invoice, Rider Assign)
│   ├── DealerReturnsScreen (Return Requests, Inspection, Approve)
│   └── DealerExchangesScreen (Replacement Order Tracker)
├── Hub & Fulfillment
│   ├── DealerHubScreen (Warehouse List, Create Hub Form)
│   ├── DealerHubOrdersScreen (Hub Inward / Outward)
│   └── DealerHubTeamScreen (Hub Staff Management)
├── Showroom & POS
│   ├── DealerShowroomsScreen (Showroom Outlets)
│   ├── DealerShowroomSalesScreen (Point of Sale Terminal)
│   ├── DealerShowroomInventoryScreen (Showroom Stock)
│   └── DealerShowroomCustomerPurchasedScreen
├── Finance & Settlements
│   ├── DealerFinancialsScreen (Wallet, Earnings)
│   ├── DealerSettlementHistoryScreen -> DealerSettlementDetailScreen (PDF Download)
│   ├── DealerRemittanceBalanceScreen
│   ├── DealerDeliveryPayoutsScreen / DealerDeliveryCollectionsScreen
│   ├── DealerTaxFilingScreen (GST / TDS Summary)
│   └── DealerInvoiceCentreScreen
└── Preferences & Organization
    ├── StoreProfileScreen
    ├── DealerProfileUpdateScreen (Business Details, KYC, Bank)
    ├── DealerServiceablePincodesScreen
    ├── DealerUsersScreen (Team Roles)
    ├── DealerSettingsScreen
    └── DealerSupportScreen (Customer Complaints Assigned to Store)
```

### 12.3 Admin / Partner Portal Navigation Map
```
AdminStack
├── AdminDashboardScreen (System Health, GMV, Orders, Registrations)
├── Approvals
│   ├── AdminDealerApprovalsScreen -> DealerDetailsScreen (KYC Verification)
│   └── AdminProductApprovalsScreen -> AdminProductApprovalDetailScreen
├── Catalog Master
│   ├── ManageCategoriesScreen (Category Tree, Specification Attributes)
│   ├── ManageBrandsScreen (Brand Master, Active Toggle)
│   └── ManageProductsScreen (Platform Catalog Moderation)
├── Support & Helpdesk
│   ├── HelpdeskQueueScreen (L1 Operator Queue, SLA Breach Filter, Reply)
│   ├── BackofficeQueueScreen (L2 Escalated Queue, Specialist Reassignment)
│   └── AdminTicketDetailScreen (Contextual Order Viewer, Internal Notes)
├── Platform & Logistics
│   ├── LogisticsDashboardScreen (Logistics Partners, Live Runs)
│   ├── ManageLogisticsPartnersScreen
│   ├── ManageRidersScreen -> ManageRiderFormScreen
│   └── ManageUsersScreen (Staff & Operator Role Provisioning)
├── Finance & Compliance
│   ├── AdminSettlementListScreen -> AdminSettlementDetailScreen (L1/L2 Approval, PDF)
│   ├── TaxSettingsScreen (GST Rates & HSN Slabs)
│   ├── AdminTDSConfigScreen (Section 194O Rates & Surcharges)
│   ├── AdminBillingConfigScreen (Marketplace & Logistics Slabs)
│   ├── AdminDealerRemittanceScreen & AdminLogisticsCODScreen
│   ├── AdminReturnsScreen (Refund Authorizations)
│   └── FinanceReportsScreen & AdminReportsScreen
└── Super Admin Master (SuperAdminSidebar)
    ├── ManagePartnersScreen (Tenant Organization Licensing & Quotas)
    └── AdminRewardSettingsScreen (Reward Rules & Leaderboard Controls)
```

---

## 13. API-to-Workflow Mapping

| Workflow Area | Screen Name | HTTP Method | API Endpoint | Request Body / Query Params | Database Models Touched | Next UI State / Outcome |
|---|---|---|---|---|---|---|
| **Customer Auth** | `RegisterScreen` | `POST` | `/api/v1/auth/customer/register-request` | `{"identifier": phone}` | `CustomerUser` | OTP sent notification |
| **Customer Auth** | `RegisterScreen` | `POST` | `/api/v1/auth/customer/register-verify` | `{"identifier": phone, "otp": code, "full_name": name}` | `CustomerUser`, `CustomerReferralProfile`, `Wallet` | JWT token returned $\to$ Navigate `HomeScreen` |
| **Customer Auth** | `LoginScreen` | `POST` | `/api/v1/auth/customer/login-request` | `{"identifier": phone}` | `CustomerUser` | OTP sent notification |
| **Customer Auth** | `LoginScreen` | `POST` | `/api/v1/auth/customer/login-verify` | `{"identifier": phone, "otp": code}` | `CustomerUser` | JWT token returned $\to$ Navigate `HomeScreen` |
| **Staff Auth** | `AdminLoginScreen` | `POST` | `/api/v1/auth/login` | `{"identifier": email, "password": pass}` | `User`, `Dealer`, `Partner` | JWT token returned $\to$ Role Portal Stack |
| **Catalog** | `HomeScreen` | `GET` | `/api/v1/categories` | `?skip=0&limit=1000` | `Category`, `CategoryAttribute` | Render root category circles |
| **Catalog** | `SearchScreen` | `GET` | `/api/v1/products/search` | `?q=query&brand_id=X&min_price=Y...` | `Product`, `SearchHistory` | Render filtered product grid |
| **Catalog** | `ProductDetailScreen` | `GET` | `/api/v1/products/{id}` | Path: `product_id` | `Product`, `Category`, `Brand`, `Dealer` | Render product details & specs |
| **Cart** | `ProductDetailScreen` | `POST` | `/api/v1/cart` | `{"product_id": uuid, "quantity": 1}` | `CartItem`, `Product` | Item added $\to$ Badge updated |
| **Cart** | `CartScreen` | `GET` | `/api/v1/cart` | None (Bearer token) | `CartItem`, `Product`, `Dealer` | Render cart summary |
| **Checkout** | `CheckoutScreen` | `POST` | `/api/v1/orders` | `OrderRequest` (address, payment_method, coupon) | `Order`, `OrderItem`, `Product`, `CartItem` | Order placed $\to$ `OrderSuccessScreen` |
| **Customer Support**| `CreateTicketScreen` | `POST` | `/api/v1/support-tickets/` | `SupportTicketCreate` (order_id, reason, text) | `SupportTicket`, `TicketMessage` | Ticket created $\to$ `TicketDetailScreen` |
| **Dealer Product** | `AddProductScreen` | `POST` | `/api/v1/products` | `ProductCreate` (name, category_id, attributes, HSN) | `Product`, `CategoryAttribute`, `Dealer` | Product saved $\to$ Pending approval badge |
| **Dealer Product** | `AddProductScreen` | `PUT` | `/api/v1/products/{id}` | `ProductUpdate` (updated fields) | `Product` | Product resubmitted $\to$ Pending badge |
| **Dealer Order** | `DealerOrdersScreen` | `PUT` | `/api/v1/dealers/order-items/{id}` | `{"status": "packaging"}` | `OrderItem`, `Order` | Order item status updated |
| **Dealer Dispatch**| `DealerOrdersScreen` | `POST` | `/api/v1/dealers/order-items/{id}/assign-rider` | `{"rider_id": rider_id}` | `OrderItem`, `DeliveryRider`, `Order` | Item assigned $\to$ Out for delivery |
| **Rider Delivery** | `RiderDashboardScreen`| `PUT` | `/api/v1/riders/tasks/{id}/status` | `?status=delivered&rider_payment_method=cash` | `OrderItem`, `Order`, `RiderEarning`, `DeliveryRider` | Marked DELIVERED, earnings credited |
| **Admin Product** | `AdminProductApprovals`| `PUT` | `/api/v1/admin/products/{id}/approve` | Path: `product_id` | `Product` | Product live on store |
| **Admin Product** | `AdminProductApprovals`| `PUT` | `/api/v1/admin/products/{id}/reject` | `{"reason": "rejection note"}` | `Product` | Product marked rejected |
| **Admin Settlement**| `AdminSettlements` | `POST` | `/api/v1/admin/settlements/generate` | `{"period_start": d1, "period_end": d2}` | `Settlement`, `SettlementItem`, `OrderItem` | Settlement created (DRAFT) |
| **Admin Settlement**| `AdminSettlementDetail`| `POST` | `/api/v1/admin/settlements/{id}/l2-approve` | Path: `settlement_id` | `Settlement` | Status $\to$ `APPROVED_L2` |
| **Admin Settlement**| `AdminSettlementDetail`| `POST` | `/api/v1/admin/settlements/{id}/paid` | `{"payout_reference": "UTR123"}` | `Settlement`, `DealerRemittance` | Status $\to$ `PAID`, UTR recorded |

---

## 14. Important Database & State Transitions

### 14.1 Order & OrderItem Status Lifecycle

```mermaid
stateDiagram-v2
    [*] --> PENDING: Order Placed
    PENDING --> CONFIRMED: Payment verified / COD confirmed
    CONFIRMED --> PACKAGING: Dealer begins packing
    PACKAGING --> PACKED: Packing complete
    PACKED --> AT_HUB: Inwarded at Delivery Hub
    PACKED --> DISPATCHED: Handed to Courier / Rider
    AT_HUB --> DISPATCHED: Hub dispatches item
    DISPATCHED --> OUT_FOR_DELIVERY: Rider en route to customer
    OUT_FOR_DELIVERY --> DELIVERED: Customer receives parcel
    OUT_FOR_DELIVERY --> UNDELIVERED: Delivery failed (attempts < 3)
    UNDELIVERED --> OUT_FOR_DELIVERY: Re-attempt delivery
    UNDELIVERED --> RETURNED: Max 3 attempts reached (Auto-return)
    CONFIRMED --> CANCELLED: Customer cancels before dispatch
    DELIVERED --> RETURN_REQUESTED: Customer requests return
    RETURN_REQUESTED --> REFUNDED: Return inspected & refund approved
```

---

## 15. Workflow Prerequisites

These prerequisites must be established before running specific test flows:

| Workflow Area | Target Workflow | Mandatory Prerequisites |
|---|---|---|
| **Customer Shopping** | Checkout & Order Placement | 1. Active Customer Account (`customer_users`).<br>2. Approved Product (`is_approved=True, is_active=True, is_deleted=False`).<br>3. Active Dealer with active access status.<br>4. Stock quantity $\ge 1$ in `products` / `product_inventories`.<br>5. Valid Address record for customer with matching serviceable pincode. |
| **Dealer Operations** | Product Creation & Submission | 1. Verified & Approved Dealer (`dealers.is_approved=True, access_status='active'`).<br>2. Active Category Hierarchy with defined Mandatory Attributes.<br>3. Active Brand record.<br>4. Valid HSN Code and Tax Category. |
| **Dealer Operations** | Order Dispatch via Rider | 1. Order Item in `confirmed` or `packed` state.<br>2. Approved and Active `DeliveryRider` record assigned to dealer's hub/zone. |
| **Rider Delivery** | Task Completion & COD | 1. Order item assigned to rider (`rider_id` set, status `dispatched` or `out_for_delivery`).<br>2. Rider authenticated with active rider profile. |
| **Product Approval** | Admin Product Review | 1. Authenticated User with `admin` / `super_admin` / `partner_catalog_manager` role.<br>2. Product record with `is_approved=False, is_deleted=False`. |
| **Support Helpdesk**| Ticket Escalation to Backoffice | 1. Existing `SupportTicket` in stage `HELPDESK`.<br>2. Authenticated operator with `partner_helpdesk_operator` or supervisor role. |
| **Settlement Payout**| Settlement Generation & L2 Approval | 1. Delivered Order Items where `delivered_at + protection_window < current_date`.<br>2. Configured TDS and Billing Slabs in database.<br>3. Authenticated `admin` / `super_admin` / `partner_finance_specialist`. |

---

## 16. Complete Positive Workflow Inventory

### 16.1 Customer Positive Workflows
- **WF-CUST-01:** Customer Registration via OTP & Profile Setup
- **WF-CUST-02:** Customer Login via OTP
- **WF-CUST-03:** Home Screen Category Hierarchy Browsing (Root $\to$ Sub $\to$ Leaf)
- **WF-CUST-04:** Keyword Search with Autocomplete & Dynamic Filter Refinement
- **WF-CUST-05:** Flash Sale Browsing & Product Selection
- **WF-CUST-06:** Product Detail Inspection, Variant Switching & Pincode Check
- **WF-CUST-07:** Add to Cart, View Cart & Quantity Update
- **WF-CUST-08:** Direct "Buy Now" Instant Checkout
- **WF-CUST-09:** Add / Select Delivery Address
- **WF-CUST-10:** Apply Coupon Code & Redeem Wallet Credits at Checkout
- **WF-CUST-11:** Complete Order Placement via Cash on Delivery (COD)
- **WF-CUST-12:** Complete Order Placement via Online MockPay (Card/UPI)
- **WF-CUST-13:** View Order History & Real-Time Item Delivery Timeline
- **WF-CUST-14:** Download Order Tax Invoice PDF
- **WF-CUST-15:** Cancel Order prior to Dispatch
- **WF-CUST-16:** Request Product Return with Reason & Photos
- **WF-CUST-17:** Request Product Exchange for Alternate Size/Variant
- **WF-CUST-18:** Raise Contextual Helpdesk Support Ticket on Order Item
- **WF-CUST-19:** Chat with Support Agent & Submit Post-Resolution Feedback
- **WF-CUST-20:** Spin & Win Reward Wheel & View Customer Wallet Balance
- **WF-CUST-21:** Customer Profile Update & Address Book Management
- **WF-CUST-22:** Customer Logout

### 16.2 Dealer Positive Workflows
- **WF-DEAL-01:** Dealer Self-Registration (OTP $\to$ KYC Business Details)
- **WF-DEAL-02:** Complete Dealer Profile Submission (Awaiting Admin Approval)
- **WF-DEAL-03:** Dealer Staff Login & Dashboard KPI Review
- **WF-DEAL-04:** Add Product with 3-Level Category, Mandatory Attributes & HSN
- **WF-DEAL-05:** Allocate Product Stock to Primary Warehouse Hub
- **WF-DEAL-06:** View Product Catalog with Approval Status Badges
- **WF-DEAL-07:** View Product Rejection Reason Banner
- **WF-DEAL-08:** Edit & Resubmit Rejected Product
- **WF-DEAL-09:** View New Incoming Orders
- **WF-DEAL-10:** Pack Order Item (Transition: `confirmed` $\to$ `packaging` $\to$ `packed`)
- **WF-DEAL-11:** Assign Own Delivery Rider to Packed Order Item
- **WF-DEAL-12:** Assign Order Item to Central Delivery Hub
- **WF-DEAL-13:** Inspect Inbound Customer Returns & Approve Restock
- **WF-DEAL-14:** View Serviceable Pincodes & Add New Delivery Zone
- **WF-DEAL-15:** View Dealer Settlement History & Download Settlement Tax PDF
- **WF-DEAL-16:** View Remittance Balances (COD Collections vs Payouts)
- **WF-DEAL-17:** Create & Manage Delivery Hubs / Warehouses
- **WF-DEAL-18:** Manage Store POS Terminal & Showroom In-Person Sales
- **WF-DEAL-19:** Manage Dealer Team Roles (Manager, Inventory, Orders, Finance)
- **WF-DEAL-20:** Dealer Password Change via OTP Verification

### 16.3 Partner & Helpdesk Positive Workflows
- **WF-PART-01:** Partner / Admin Login & Role-Based Dashboard Triage
- **WF-PART-02:** Helpdesk L1 Operator View Assigned Queue & Chat with Customer
- **WF-PART-03:** Helpdesk Operator Escalate Ticket to Backoffice (L2)
- **WF-PART-04:** Backoffice Operator Assign Complaint to Department Specialist
- **WF-PART-05:** Finance Specialist Execute Department Action (Refund / Adjustment)
- **WF-PART-06:** Resolve Support Ticket & Trigger Customer Feedback Survey
- **WF-PART-07:** Catalog Manager Review & Approve Dealer Product Submission
- **WF-PART-08:** Catalog Manager Reject Dealer Product with Structured Feedback Note
- **WF-PART-09:** Platform Admin Review Dealer Onboarding KYC & Approve Seller Account
- **WF-PART-10:** Generate Financial Settlement Cycle for Mature Delivered Orders
- **WF-PART-11:** Finance Specialist Review & Execute Level 1 Settlement Approval
- **WF-PART-12:** Platform Admin Execute Level 2 (Final) Settlement Approval
- **WF-PART-13:** Mark Settlement as PAID with Bank UTR Reference

### 16.4 Super Admin Positive Workflows
- **WF-SUPA-01:** Super Admin Login & Governance Dashboard Overview
- **WF-SUPA-02:** Create New Partner Tenant Organization with License Key & Quotas
- **WF-SUPA-03:** Edit / Deactivate Partner Organization
- **WF-SUPA-04:** Create Root Category, Subcategory & Leaf Category Hierarchy
- **WF-SUPA-05:** Define Mandatory & Variant Specification Attributes on Categories
- **WF-SUPA-06:** Create & Manage Global Brands Master
- **WF-SUPA-07:** Configure GST Tax Slabs & HSN Schedulers
- **WF-SUPA-08:** Configure Section 194O TDS Rates & Annual Thresholds
- **WF-SUPA-09:** Configure Multi-Tier Billing Slabs (Marketplace, Marketing, Logistics)
- **WF-SUPA-10:** Provision Platform Staff Users & Assign Specialized Roles

### 16.5 Rider & Logistics Positive Workflows
- **WF-RIDE-01:** Rider Login & Active Tasks Queue Review
- **WF-RIDE-02:** Rider Start Delivery Run (`dispatched` $\to$ `out_for_delivery`)
- **WF-RIDE-03:** Rider Complete Delivery with COD Cash / UPI Collection
- **WF-RIDE-04:** Rider View Earnings Ledger & Payout History
- **WF-RIDE-05:** Rider Pick Up Customer Return Parcel & Return to Hub
- **WF-LOGI-01:** Logistics Admin View Fleet Dashboard & Assign 3PL Couriers

---

## 17. Future Playwright Test Scenario Inventory

| Scenario ID | Primary Actor | Test Scenario Name | Priority | Type | Pre-Conditions | Core Action Steps | Expected Final Assertion |
|---|---|---|---|---|---|---|---|
| **E2E-CUST-001** | Customer | Successful OTP Registration & Profile Creation | P0 (Critical) | Happy Path | Unregistered 10-digit mobile number | 1. Open `/invite`<br>2. Submit mobile number<br>3. Enter OTP `123456` & Name<br>4. Submit form | User lands on `HomeScreen`, token saved in storage, wallet initialized |
| **E2E-CUST-002** | Customer | Successful OTP Login | P0 (Critical) | Happy Path | Existing active customer account | 1. Open `/login`<br>2. Enter phone<br>3. Enter OTP `123456`<br>4. Tap Verify | Lands on `HomeScreen`, cart restored from server |
| **E2E-CUST-003** | Customer | 3-Level Category Discovery to Product Detail | P1 (High) | Happy Path | Seeded 3-level categories with approved products | 1. Tap Root Cat "Electronics"<br>2. Tap Sub Cat "Audio"<br>3. Tap Leaf Cat "Headphones"<br>4. Select Product Card | `ProductDetailScreen` opens with matching product name & specs |
| **E2E-CUST-004** | Customer | Keyword Search, Autocomplete & Attribute Filter | P1 (High) | Happy Path | Catalog with tagged brand & attributes | 1. Enter query in Search<br>2. Select autocomplete item<br>3. Toggle Brand filter chip<br>4. Select result | Matching filtered cards render, clicking card opens product |
| **E2E-CUST-005** | Customer | Add to Cart & Update Quantity | P0 (Critical) | Happy Path | Active product in stock | 1. Select variant on detail page<br>2. Tap "Add to Bag"<br>3. Open `/cart`<br>4. Tap `+` quantity | Quantity increments, subtotal updates dynamically |
| **E2E-CUST-006** | Customer | End-to-End Cart Checkout with COD | P0 (Critical) | Happy Path | Items in cart, customer address exists | 1. Open `/cart`<br>2. Tap Checkout<br>3. Select Address<br>4. Select COD<br>5. Place Order | Lands on `OrderSuccessScreen`, order appears in `OrdersScreen` with status `ORDER_PLACED` |
| **E2E-CUST-007** | Customer | Instant "Buy Now" Direct Checkout | P1 (High) | Happy Path | Product in stock | 1. Tap "Buy Now" on detail screen<br>2. Select Address<br>3. Confirm order | Order created without clearing or altering existing cart items |
| **E2E-CUST-008** | Customer | Pre-Dispatch Order Cancellation | P2 (Medium) | Happy Path | Order in `ORDER_PLACED` status | 1. Open `OrderDetailScreen`<br>2. Tap "Cancel Order"<br>3. Select reason<br>4. Confirm | Order status transitions to `CANCELLED`, inventory restored |
| **E2E-CUST-009** | Customer | Raise Contextual Support Ticket on Order Item | P1 (High) | Happy Path | Delivered order item | 1. Open `OrderDetailScreen`<br>2. Tap "Get Help"<br>3. Submit complaint form | Ticket created with number `TKT-XXXXXX`, visible in `SupportTicketsScreen` |
| **E2E-DEAL-001** | Dealer | Dealer Self-Registration & Profile Completion | P0 (Critical) | Happy Path | New dealer email & business data | 1. Fill `DealerSignupScreen`<br>2. Verify OTP<br>3. Complete store profile<br>4. Submit | Dealer status set to `profile_status='pending'`, awaiting admin approval |
| **E2E-DEAL-002** | Dealer | Create New Product with Dynamic Attributes & Tax | P0 (Critical) | Happy Path | Approved dealer account | 1. Open `AddProductScreen`<br>2. Select Category cascade<br>3. Fill dynamic specs & HSN<br>4. Submit | Product created with badge `Pending Approval` |
| **E2E-DEAL-003** | Dealer | Order Item Packaging & Rider Assignment | P0 (Critical) | Happy Path | Customer placed order for dealer product | 1. Open `DealerOrdersScreen`<br>2. Pack item (`packaging` $\to$ `packed`)<br>3. Assign available rider | Order item status updates to `dispatched` / `out_for_delivery` |
| **E2E-DEAL-004** | Dealer | View Rejection Reason & Resubmit Product | P1 (High) | Happy Path | Product rejected by admin | 1. Open `DealerProductViewScreen`<br>2. Read rejection note<br>3. Edit fields & save | Product re-enters `Pending Approval` moderation queue |
| **E2E-PART-001** | Partner Admin | Review & Approve Dealer Product Submission | P0 (Critical) | Happy Path | Product in pending approval state | 1. Open `AdminProductApprovalsScreen`<br>2. Inspect specs & HSN<br>3. Tap Approve | Product status becomes `is_approved=True`, appears in customer catalog |
| **E2E-PART-002** | Partner Admin | Reject Dealer Product with Structured Note | P1 (High) | Happy Path | Product in pending approval state | 1. Open `AdminProductApprovalsScreen`<br>2. Tap Reject<br>3. Enter reason note<br>4. Submit | Product status remains `is_approved=False`, note saved in `reject_reasons` |
| **E2E-PART-003** | Helpdesk Op | Triage Customer Ticket & Escalate to Backoffice | P1 (High) | Happy Path | Open ticket in `HelpdeskQueue` | 1. Open ticket in `HelpdeskQueueScreen`<br>2. Send customer message<br>3. Tap Escalate | Ticket stage changes to `BACKOFFICE`, moves to `BackofficeQueueScreen` |
| **E2E-PART-004** | Finance Admin | Generate Settlement Cycle & Multi-Stage Approval | P0 (Critical) | Happy Path | Delivered orders past protection window | 1. Generate settlement cycle<br>2. Execute L1 approval<br>3. Execute L2 approval<br>4. Mark PAID with UTR | Settlement status transitions `DRAFT` $\to$ `APPROVED_L1` $\to$ `APPROVED_L2` $\to$ `PAID` |
| **E2E-RIDE-001** | Delivery Rider | Last-Mile Delivery Completion & COD Collection | P0 (Critical) | Happy Path | Task assigned to rider | 1. Open `RiderDashboardScreen`<br>2. Start task (`out_for_delivery`)<br>3. Mark delivered with cash | Item status updated to `DELIVERED`, rider earning credited |
| **E2E-SUPA-001** | Super Admin | Tenant Partner Organization Creation & Quota Setup| P1 (High) | Happy Path | Super Admin credentials | 1. Open `ManagePartnersScreen`<br>2. Enter organization details & key<br>3. Submit | Partner record created, enables partner staff onboarding |
| **E2E-SUPA-002** | Super Admin | Master 3-Level Category & Specification Engine | P0 (Critical) | Happy Path | Super Admin credentials | 1. Create Root $\to$ Sub $\to$ Leaf categories<br>2. Attach mandatory attributes | Attributes enforced on dealer creation forms & customer filters |

---

## 18. Missing / Partially Implemented Workflows

During this exhaustive end-to-end code audit across backend routes and frontend screens, the following implementation statuses were established:

1. **Third-Party Real Payment Gateway (Razorpay/Stripe Live SDK):**
   - **Status:** `PARTIALLY IMPLEMENTED` (MockPay simulation fully functional; production webhook integration stubs present in `routers/payments.py`).
2. **Automated Live GPS Rider Map Tracking on Customer UI:**
   - **Status:** `PARTIALLY IMPLEMENTED` (Backend supports lat/long updates on `DeliveryRider`; frontend renders static address coordinates and status timeline rather than live vector socket stream).
3. **Automated Customer Bank Account Verification (Penny Drop):**
   - **Status:** `NOT FOUND` (Bank details stored with AES encryption; automated IMPS penny verification not implemented).
4. **Automated SMS Gateway Webhook Delivery Receipts (DLR):**
   - **Status:** `PARTIALLY TRACEABLE` (SMS service logs OTP to console and external provider; asynchronous delivery receipt callback endpoint not registered).
5. **Customer Social Media OAuth Login (Google/Apple Sign-In):**
   - **Status:** `NOT IMPLEMENTED` (Design explicitly uses passwordless mobile SMS/Email OTP).

---

## 19. Ambiguities & Areas Requiring Verification

1. **Dealer Password Reset via OTP:**
   - The backend endpoint `/api/v1/auth/set-dealer-password` allows updating passwords via email verification. When automated in Playwright, test suites should ensure dealer session cookies/tokens are flushed and refreshed after password mutation.
2. **Protection Window Duration for Settlements:**
   - Global default protection window is configured to 7-14 days. For Playwright automated testing of settlement cycles, test database seed scripts should seed orders with backdated `delivered_at` timestamps (e.g. `now - 15 days`) to trigger positive settlement eligibility.

---

## 20. Final End-to-End Workflow Summary

This complete discovery establishes that the OnlineshopApp platform is a fully realized, multi-tier enterprise e-commerce system featuring:
- **Clean Authentication Separation:** Mobile OTP for public customers; hardened bcrypt with lockout governance for staff and partners.
- **Robust 3-Level Recursive Catalog:** Unified attribute inheritance driving dealer forms and customer faceted search.
- **Strict Seller-to-Moderator Lifecycles:** Products and sellers require formal verification with actionable rejection auditing.
- **Granular Line-Item Fulfillment:** Independent package tracking through riders, hubs, or 3PL logistics.
- **Context-Aware Tiered Helpdesk:** Automatic SLA tracking with multi-stage operational escalations.
- **Comprehensive Financial Settlements:** Multi-tier fee calculation with GST/TDS Section 194O tax compliance.

This document serves as the complete operational specification and blueprint for developing the comprehensive Playwright End-to-End test suite.
