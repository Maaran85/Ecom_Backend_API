# Partner B2B Product Creation & Ownership Resolution Fix Report

**Repositories Involved:**
- Backend: `Ecom_Backend_API`
- Frontend: `Ecom_Frontend_App`
**Target Screen:** `/admin/PartnerB2BProducts` (`PartnerB2BProductsScreen.tsx`)
**Date:** November 15, 2026

---

## 1. Executive Summary & Root Cause Analysis

### Problem Statement
On the Partner B2B Products page (`/admin/PartnerB2BProducts`), while dynamic category attributes and authenticated image uploads were working, clicking **Add to Catalog** resulted in a backend 400 rejection:
```json
{
  "detail": "Either dealer_id or partner_id must be provided for product ownership."
}
```

### Root Cause Analysis
1. **User Role Separation & Ownership Context:**
   - In `Ecom_Backend_API`, the `products` table was updated to support both Dealer-owned products (`dealer_id`) and Partner-owned products (`partner_id`) subject to the single-owner invariant:
     $$\text{Exactly one of } (\text{dealer\_id}, \text{partner\_id}) \text{ must be non-null}$$
   - When an authenticated Partner user creates a product, their `partner_id` is linked to their user account (`current_user.partner_id`).
   - However, when an Administrator (`admin`, `super_admin`) accesses `/admin/PartnerB2BProducts`, the administrator does **not** have a `partner_id` on their `User` record.
   - In the frontend `PartnerB2BProductsScreen.tsx`, the form payload constructed in `handleAddProduct` was only passing `name`, `description`, `category_id`, `dealer_price`, `mrp`, `hsn_code`, `images`, `attributes`, and boolean flags, without `partner_id`.
   - In `routers/products.py`, the product creation logic expected either an explicit `product_in.dealer_id` or `product_in.partner_id`, or a fallback to `current_user.dealer_id` or `current_user.partner_id`. Since neither was present when an Admin submitted the form, the backend returned the 400 error.

2. **Frontend Partner Selection Context:**
   - The UI lacked a mechanism for Admins to designate which Partner organization the B2B catalog item belonged to.
   - For Partner staff users, the UI did not automatically populate or display their bound Partner organization in the product creation payload.

---

## 2. Architecture & Implementation of Product Ownership Resolution

### Backend: `routers/products.py`

1. **Role Differentiation:**
   - Disaggregated user roles into:
     - `is_admin`: `ADMIN`, `SUPER_ADMIN`
     - `is_dealer_user`: `DEALER`, `DEALER_STAFF`
     - `is_partner_user`: `PARTNER`, `PARTNER_ADMIN`, `PARTNER_STAFF`, `PARTNER_CATALOG_MANAGER`

2. **Strict Ownership Resolution Rules in `create_product`:**
   - **Partner Staff:**
     - Must have a valid `current_user.partner_id`.
     - Cross-partner tampering prevention: If the client passes `product_in.partner_id` that differs from `current_user.partner_id`, raises `HTTP 403 Forbidden` (`"Cannot create products on behalf of another partner organization."`).
     - Product is assigned `db_product.partner_id = current_user.partner_id` and `db_product.dealer_id = None`.
     - Catalog approval defaults to `is_approved = False` for partner submissions.
   - **Dealer User:**
     - Must have a valid `current_user.dealer_id`.
     - Product is assigned `db_product.dealer_id = current_user.dealer_id` and `db_product.partner_id = None`.
   - **Admin / Super Admin:**
     - Admins must specify product ownership explicitly.
     - Dual ownership rejection: If both `partner_id` and `dealer_id` are provided, raises `HTTP 400 Bad Request` (`"Product cannot specify both dealer_id and partner_id simultaneously."`).
     - Partner validation: If `partner_id` is supplied, checks that the partner exists and `is_active is True` in the database; if invalid or inactive, raises `HTTP 400 Bad Request` (`"Specified partner not found or inactive."`).
     - Dealer validation: If `dealer_id` is supplied, checks that the dealer exists and `is_active is True`.
     - Missing ownership: If neither is provided, raises `HTTP 400 Bad Request` (`"Either dealer_id or partner_id must be provided for product ownership."`).
     - Approvals: Admin creations default to `is_approved = True`.

3. **Single-Owner Invariant Enforcement:**
   - Enforced before persistence:
     ```python
     has_dealer = db_product.dealer_id is not None
     has_partner = db_product.partner_id is not None
     if not (has_dealer ^ has_partner):
         raise HTTPException(
             status_code=status.HTTP_400_BAD_REQUEST,
             detail="Product must have exactly one owner: either dealer_id or partner_id."
         )
     ```

4. **Catalog Filtering in `get_products`:**
   - Added `is_partner_product: Optional[bool] = None` query parameter.
   - When `is_partner_product is True`, queries products with `partner_id.is_not(None)`.
   - When `is_partner_product is False`, queries products with `dealer_id.is_not(None)`.

---

### Frontend: `PartnerB2BProductsScreen.tsx` & Services

1. **Service Layer Updates:**
   - `services/authService.ts`: Added `partner_id?: number | null; partner?: { id: number; partner_name?: string; name?: string; } | null;` to the `User` model.
   - `services/productService.ts`: Added `partner_id?: number | null; dealer_id?: string | null` to the `Product` interface and `is_partner_product?: boolean` to `ProductListParams`.

2. **Role-Aware Ownership UX:**
   - **For Admin Users:**
     - Fetches active platform partners via `/admin/platform-partners`.
     - Top search bar includes a **Filter by Partner** dropdown to inspect specific partner catalogs.
     - Add Product modal includes a mandatory **Partner Organization** selector dropdown (`Picker` / web `<select>`).
     - Enforces client-side validation alerting the user if no partner is selected.
   - **For Partner Staff Users:**
     - Automatically resolves partner ID from `user.partner_id` or `user.partner.id`.
     - Displays a designated green badge: `📌 Assigned to: [Partner Name]`.
   - **Payload Injection:**
     - In `handleAddProduct`, assigns `partner_id: targetPartnerId` in the creation payload, fulfilling the backend ownership contract.

---

## 3. Automated Verification

### Backend Automated Test Suite (`tests/test_partner_b2b_product_ownership.py`)
A comprehensive test suite with 7 automated test cases was run using pytest against the real database using `NullPool`:

| # | Test Case | Target Invariant | Result |
|---|-----------|------------------|--------|
| 1 | `test_partner_staff_creates_product_ownership` | Auto-resolves `partner_id`, `dealer_id = None`, sets `is_approved = False`, saves category attributes | **PASSED** |
| 2 | `test_dealer_creates_product_ownership` | Auto-resolves `dealer_id`, `partner_id = None` | **PASSED** |
| 3 | `test_admin_creates_product_with_explicit_partner` | Admin designates partner, assigns `partner_id`, `is_approved = True` | **PASSED** |
| 4 | `test_admin_creates_product_missing_ownership_rejected` | Admin omitting partner/dealer is rejected with 400 Bad Request | **PASSED** |
| 5 | `test_partner_staff_cross_partner_rejected` | Partner staff passing a different partner ID is rejected with 403 Forbidden | **PASSED** |
| 6 | `test_admin_conflicting_ownership_rejected` | Providing both `partner_id` and `dealer_id` is rejected with 400 Bad Request | **PASSED** |
| 7 | `test_admin_inactive_or_invalid_partner_rejected` | Non-existent partner ID is rejected with 400 Bad Request | **PASSED** |

**Execution Output:**
```
======================= 7 passed, 79 warnings in 42.52s =======================
```

### Frontend TypeScript Verification
Executed TypeScript compiler on `PartnerB2BProductsScreen.tsx`:
```bash
npx tsc screens/admin/PartnerB2BProductsScreen.tsx --noEmit --skipLibCheck --jsx react-jsx --esModuleInterop
```
**Result:** Exited with code 0 (Zero type errors).

---

## 4. Summary of Modified Files

### Backend (`Ecom_Backend_API`)
- [`routers/products.py`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/routers/products.py): Implemented role-based ownership resolution, single-owner validation, partner authorization checks, and `is_partner_product` filtering.
- [`tests/test_partner_b2b_product_ownership.py`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Backend_API/tests/test_partner_b2b_product_ownership.py): Automated test suite for ownership resolution.

### Frontend (`Ecom_Frontend_App`)
- [`screens/admin/PartnerB2BProductsScreen.tsx`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/screens/admin/PartnerB2BProductsScreen.tsx): Added partner selection UI for Admins, badge for Partner staff, partner filter bar, and payload ownership binding.
- [`services/productService.ts`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/services/productService.ts): Added `partner_id` to interfaces and `is_partner_product` query param.
- [`services/authService.ts`](file:///c:/Users/vidhy/OneDrive/Documents/project/freelance/Ecom_Frontend_App/services/authService.ts): Added partner fields to `User` interface.
