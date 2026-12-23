import logging
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, update, func
from sqlalchemy.orm import selectinload, joinedload
from typing import Any, List

from core.database import get_db
from core.money import money_2dp

gst_logger = logging.getLogger("gst")
from core.permissions import get_current_active_user
from schemas.cart import CartItem, CartItemCreate, CartItemUpdate, Order
from models.cart import CartItem as CartItemModel, Order as OrderModel, OrderItem as OrderItemModel, OrderStatus
from models.product import Product as ProductModel, Category as CategoryModel
from models.dealer import Dealer as DealerModel
from models.user import User
from models.customer_user import CustomerUser
from models.coupon import Coupon as CouponModel, CouponUsage as CouponUsageModel
from models.order_return import OrderReturn as OrderReturnModel
from models.invoice import OrderInvoice as OrderInvoiceModel
from models.address import Address as AddressModel
from fastapi.responses import StreamingResponse

from services.notification import EmailService
from datetime import datetime, timezone
from pydantic import BaseModel
from typing import Optional
from uuid import UUID
import secrets
import string
from services.tax_service import TaxService
from models.tax import TaxLedger

def generate_order_number():
    """Generate a unique 10-digit numeric string."""
    return ''.join(secrets.choice(string.digits) for _ in range(10))

class OrderRequest(BaseModel):
    coupon_code: Optional[str] = None
    payment_method: str = "COD"
    address_id: Optional[int] = None
    billing_address_id: Optional[int] = None
    use_wallet: Optional[bool] = False
    wallet_amount: Optional[float] = None

    # Buy Now fields
    is_buy_now: Optional[bool] = False
    product_id: Optional[UUID] = None
    variant_id: Optional[UUID] = None
    quantity: Optional[int] = 1
    size: Optional[str] = None

router = APIRouter()

# Cart endpoints
@router.post("/cart", response_model=CartItem, tags=["cart"])
async def add_to_cart(
    item_in: CartItemCreate, 
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Add item to cart or update quantity if already exists"""
    from sqlalchemy import insert as sql_insert
    customer_id = int(current_user.id)
    product_id = item_in.product_id
    variant_id = item_in.variant_id
    quantity = int(item_in.quantity)
    
    print(f"[DEBUG] ADD TO CART: product_id={product_id}, variant_id={variant_id}, quantity={quantity}")
    
    # Verify product exists, is approved, and seller is active
    prod_check = await db.execute(
        select(ProductModel)
        .join(DealerModel, ProductModel.dealer_id == DealerModel.id)
        .where(
            ProductModel.id == product_id,
            ProductModel.is_deleted == False,
            ProductModel.is_approved == True,
            DealerModel.access_status == 'active',
            DealerModel.is_active == True,
            DealerModel.is_deleted == False
        )
    )
    product_exists = prod_check.scalar_one_or_none()
    if product_exists is None:
        raise HTTPException(
            status_code=400,
            detail="This product is currently unavailable or the seller is inactive."
        )

    # Validate delivery PIN code if provided
    if getattr(item_in, 'pincode', None) and str(item_in.pincode).strip():
        clean_pincode = str(item_in.pincode).strip()
        from services.delivery_pricing_service import check_serviceability_full
        serv_res = await check_serviceability_full(
            db=db,
            pincode=clean_pincode,
            dealer_id=product_exists.dealer_id,
            product_id=product_id,
            variant_id=variant_id,
            quantity=quantity
        )
        if not serv_res.is_serviceable:
            raise HTTPException(
                status_code=400,
                detail=f"Item '{product_exists.name}' cannot be delivered to PIN code {clean_pincode}. {serv_res.message}"
            )

    # Check if item with SAME product AND same size AND same variant already in cart
    cart_match_conds = [
        CartItemModel.customer_id == customer_id, 
        CartItemModel.product_id == product_id,
    ]
    if variant_id is not None:
        cart_match_conds.append(CartItemModel.variant_id == variant_id)
    else:
        cart_match_conds.append(CartItemModel.variant_id.is_(None))

    if item_in.size:
        cart_match_conds.append(CartItemModel.size == item_in.size)
    else:
        cart_match_conds.append((CartItemModel.size.is_(None)) | (CartItemModel.size == ""))

    result = await db.execute(
        select(CartItemModel.id, CartItemModel.quantity)
        .where(*cart_match_conds)
    )
    existing = result.first()

    if existing:
        # Update quantity
        await db.execute(
            update(CartItemModel)
            .where(CartItemModel.id == existing.id)
            .values(quantity=existing.quantity + quantity)
            .execution_options(synchronize_session=False)
        )
    else:
        await db.execute(
            sql_insert(CartItemModel).values(
                customer_id=customer_id,
                product_id=product_id,
                variant_id=variant_id,
                quantity=quantity,
                size=item_in.size,
                variant_attributes=item_in.variant_attributes
            )
        )

    await db.commit()

    # Re-fetch with eager loading
    res = await db.execute(
        select(CartItemModel)
        .where(
            CartItemModel.customer_id == customer_id, 
            CartItemModel.product_id == product_id,
            CartItemModel.variant_id == variant_id,
            CartItemModel.size == item_in.size
        )
        .options(
            joinedload(CartItemModel.product).options(
                joinedload(ProductModel.dealer),
                joinedload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            joinedload(CartItemModel.variant).options(
                joinedload(ProductModel.dealer)
            )
        )
    )
    cart_item = res.scalar_one_or_none()
    if not cart_item:
        res = await db.execute(
            select(CartItemModel)
            .where(CartItemModel.customer_id == customer_id, CartItemModel.product_id == product_id)
            .options(
                joinedload(CartItemModel.product).options(
                    joinedload(ProductModel.dealer),
                    joinedload(ProductModel.category).selectinload(CategoryModel.attributes),
                    selectinload(ProductModel.children).selectinload(ProductModel.children)
                ),
                joinedload(CartItemModel.variant).options(
                    joinedload(ProductModel.dealer)
                )
            )
            .limit(1)
        )
        cart_item = res.scalar_one()

    return cart_item

@router.get("/cart", response_model=List[CartItem], tags=["cart"])
async def get_cart(
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Get all items in the cart"""
    result = await db.execute(
        select(CartItemModel)
        .where(CartItemModel.customer_id == current_user.id)
        .options(
            joinedload(CartItemModel.product).options(
                joinedload(ProductModel.dealer),
                joinedload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            joinedload(CartItemModel.variant).options(
                joinedload(ProductModel.dealer)
            )
        )
    )
    items = result.scalars().all()
    cart_prods = []
    for it in items:
        if it.product:
            cart_prods.append(it.product)
        if it.variant:
            cart_prods.append(it.variant)
    if cart_prods:
        await TaxService.apply_dynamic_product_pricing(db, cart_prods)
    return items

@router.patch("/cart/{item_id}", response_model=CartItem, tags=["cart"])
async def update_cart_item(
    item_id: int,
    update_in: CartItemUpdate,
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Update cart item quantity"""
    result = await db.execute(
        select(CartItemModel.id)
        .where(CartItemModel.id == item_id, CartItemModel.customer_id == current_user.id)
    )
    if not result.first():
        raise HTTPException(status_code=404, detail="Cart item not found")
    if update_in.quantity <= 0:
        raise HTTPException(status_code=400, detail="Quantity must be at least 1")

    await db.execute(
        update(CartItemModel)
        .where(CartItemModel.id == item_id)
        .values(quantity=update_in.quantity)
        .execution_options(synchronize_session=False)
    )
    await db.commit()

    res = await db.execute(
        select(CartItemModel)
        .where(CartItemModel.id == item_id)
        .options(
            joinedload(CartItemModel.product).options(
                joinedload(ProductModel.dealer),
                joinedload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            joinedload(CartItemModel.variant).options(
                joinedload(ProductModel.dealer)
            )
        )
    )
    return res.scalar_one()

@router.delete("/cart/{item_id}", tags=["cart"])
async def remove_from_cart(
    item_id: int, 
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Remove item from cart"""
    result = await db.execute(
        delete(CartItemModel).where(
            CartItemModel.id == item_id,
            CartItemModel.customer_id == current_user.id
        )
    )
    await db.commit()
    
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Cart item not found")
    
    return {"message": "Item removed from cart"}

# Order endpoints
@router.post("/orders", response_model=List[Order], tags=["orders"])
async def create_order(
    background_tasks: BackgroundTasks,
    order_request: OrderRequest = None,
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Create order (Supports both Cart Checkout and Buy Now)"""
    customer_id = int(current_user.id)
    user_email = str(current_user.email)

    total_amount = 0.0
    total_delivery_charge = 0.0
    order_items_data = []
    stock_updates = []
    dealer_subtotals: dict[int, float] = {}

    from decimal import Decimal
    from services.fee_service import get_all_active_slabs, match_slab_from_list, resolve_slab_gst_rate, get_all_active_tax_categories
    from services.configuration_service import get_fee_config_required, get_fee_config
    active_slabs = await get_all_active_slabs(db)
    active_tax_cats = await get_all_active_tax_categories(db)
    marketplace_cfg = await get_fee_config_required(db, "marketplace_fee")
    marketing_cfg = await get_fee_config_required(db, "marketing_fee")
    logistics_cfg = await get_fee_config_required(db, "partner_logistics_fee")
    cust_ship_cfg = await get_fee_config(db, "customer_shipping_gst_rate")

    raw_mp_rate = float(marketplace_cfg.gst_rate if (marketplace_cfg and marketplace_cfg.is_gst_applicable and marketplace_cfg.gst_rate is not None) else 0.0)
    mp_rate_factor = Decimal(str(round(raw_mp_rate if raw_mp_rate < 1.0 else raw_mp_rate / 100.0, 4))) if raw_mp_rate > 0 else Decimal("0.00")
    mp_display_rate = raw_mp_rate if raw_mp_rate >= 1.0 else round(raw_mp_rate * 100.0, 2)

    if cust_ship_cfg and cust_ship_cfg.is_gst_applicable and (cust_ship_cfg.gst_rate is not None or cust_ship_cfg.value is not None):
        raw_del_rate = float(cust_ship_cfg.gst_rate if cust_ship_cfg.gst_rate is not None else cust_ship_cfg.value or 0.0)
    elif logistics_cfg and logistics_cfg.is_gst_applicable and logistics_cfg.gst_rate is not None:
        raw_del_rate = float(logistics_cfg.gst_rate)
    else:
        raw_del_rate = 0.0
    del_rate_factor = Decimal(str(round(raw_del_rate if raw_del_rate < 1.0 else raw_del_rate / 100.0, 4))) if raw_del_rate > 0 else Decimal("0.00")
    del_display_rate = raw_del_rate if raw_del_rate >= 1.0 else round(raw_del_rate * 100.0, 2)

    # Fetch buyer state_id from shipping address with strict customer ownership verification
    shipping_address_state_id = None
    shipping_address = None
    if order_request and order_request.address_id:
        addr_res = await db.execute(
            select(AddressModel)
            .options(selectinload(AddressModel.state_rel))
            .where(
                AddressModel.id == order_request.address_id,
                AddressModel.customer_id == customer_id
            )
        )
        shipping_addr = addr_res.scalar_one_or_none()
        if not shipping_addr:
            raise HTTPException(
                status_code=404,
                detail="Selected delivery address not found or does not belong to your account."
            )
        if shipping_addr and shipping_addr.state_rel:
            shipping_address_state_id = shipping_addr.state_rel.id
            shipping_address = shipping_addr
    else:
        # A delivery address is required to place an order
        raise HTTPException(
            status_code=400,
            detail="A delivery address is required to place an order."
        )

    # Verify billing address ownership if a separate billing address is specified
    if order_request and order_request.billing_address_id and order_request.billing_address_id != order_request.address_id:
        b_res = await db.execute(
            select(AddressModel.id)
            .where(
                AddressModel.id == order_request.billing_address_id,
                AddressModel.customer_id == customer_id
            )
        )
        if not b_res.scalar_one_or_none():
            raise HTTPException(
                status_code=404,
                detail="Selected billing address not found or does not belong to your account."
            )

    if order_request and order_request.is_buy_now:
        # ── PATH B: BUY NOW FLOW (Direct Purchase - Does NOT query or clear Cart) ──
        if not order_request.product_id:
            raise HTTPException(status_code=400, detail="product_id is required for Buy Now order.")

        qty = max(1, int(order_request.quantity or 1))

        # Load product directly
        prod_res = await db.execute(
            select(ProductModel)
            .where(ProductModel.id == order_request.product_id)
            .options(
                joinedload(ProductModel.dealer).selectinload(DealerModel.state_rel),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            )
        )
        product = prod_res.scalar_one_or_none()

        if not product:
            raise HTTPException(status_code=404, detail="Product not found.")
        if not product.is_approved:
            raise HTTPException(status_code=400, detail="This product is currently pending approval.")
        if product.is_deleted:
            raise HTTPException(status_code=400, detail="This product is no longer available.")
        if not product.dealer or not product.dealer.is_active or product.dealer.access_status != 'active' or getattr(product.dealer, 'is_deleted', False):
            raise HTTPException(status_code=400, detail="The seller for this product is currently inactive.")

        # Check stock (accounting for active/published auction ring-fencing)
        target_variant = None
        if order_request.variant_id:
            target_variant = next((v for v in (product.children or []) if v.id == order_request.variant_id), None)
            if not target_variant:
                res_v = await db.execute(select(ProductModel).where(ProductModel.id == order_request.variant_id))
                target_variant = res_v.scalar_one_or_none()
            if not target_variant:
                raise HTTPException(status_code=404, detail="Selected variant not found.")
            target_id = target_variant.id
        else:
            target_id = product.id

        from services.auction_service import AuctionService
        _, _, avail_stock = await AuctionService.get_available_uncommitted_inventory(
            db=db,
            product_id=target_id,
        )
        if avail_stock < qty:
            raise HTTPException(
                status_code=400,
                detail=f"Not enough stock for {product.name}. Available after auction reservations: {avail_stock}, requested: {qty}"
            )

        # Validate delivery address serviceability
        if shipping_address and shipping_address.pincode:
            from services.delivery_pricing_service import check_serviceability_full
            dest_lat = float(shipping_address.latitude) if getattr(shipping_address, 'latitude', None) else None
            dest_lon = float(shipping_address.longitude) if getattr(shipping_address, 'longitude', None) else None
            serv_res = await check_serviceability_full(
                db=db,
                pincode=shipping_address.pincode,
                dealer_id=product.dealer_id,
                product_id=product.id,
                variant_id=order_request.variant_id if getattr(order_request, 'variant_id', None) else None,
                quantity=qty,
                lat=dest_lat,
                long=dest_lon
            )
            if not serv_res.is_serviceable:
                raise HTTPException(
                    status_code=400,
                    detail=f"Item '{product.name}' cannot be delivered to PIN code {shipping_address.pincode}. {serv_res.message}"
                )

        prods_now = [product]
        if target_variant:
            prods_now.append(target_variant)
        await TaxService.apply_dynamic_product_pricing(db, prods_now)

        eff_product = target_variant if (target_variant and (target_variant.selling_price is not None or target_variant.mrp is not None or target_variant.dealer_price is not None)) else product
        price = float(eff_product.selling_price if eff_product.selling_price is not None else (eff_product.mrp or eff_product.dealer_price))
        total_amount = price * qty
        if product.dealer_id:
            dealer_subtotals[product.dealer_id] = total_amount

        buyer_state = (shipping_address.state_rel.state_code if (shipping_address and shipping_address.state_rel) else None)
        seller_state = None
        if product.dealer:
            d_rel = product.dealer.__dict__.get("state_rel")
            seller_state = getattr(product.dealer, "state_code", None) or (getattr(d_rel, "state_code", None) if d_rel else None)
            if not seller_state and shipping_address and getattr(product.dealer, "state_id", None) and getattr(shipping_address, "state_id", None) == product.dealer.state_id:
                seller_state = buyer_state
        buyer_state = str(buyer_state).strip().upper() if buyer_state else None
        seller_state = str(seller_state).strip().upper() if seller_state else None

        tax_res = await TaxService.calculate_item_tax(
            db=db,
            base_price=price,
            qty=qty,
            product_id=product.id,
            buyer_state=buyer_state,
            seller_state=seller_state,
            product=product
        )

        taxable_base = Decimal(str(tax_res.get("taxable_amount", round(price * qty, 2))))
        mp_slab_item = match_slab_from_list(active_slabs, "marketplace", taxable_base)
        if mp_slab_item and mp_slab_item.customer_percentage:
            item_mp_disp_rate, item_mp_factor, item_mp_app = resolve_slab_gst_rate(
                mp_slab_item.gst_type,
                "marketplace",
                marketplace_cfg,
                tax_categories=active_tax_cats
            )
            mp_base_dec = money_2dp(taxable_base * Decimal(str(mp_slab_item.customer_percentage)))
            mp_gst_dec = money_2dp(mp_base_dec * item_mp_factor) if item_mp_app else Decimal("0.00")
            platform_fee_total_dec = money_2dp(mp_base_dec + mp_gst_dec)
        else:
            item_mp_disp_rate = 0.0
            mp_base_dec = Decimal("0.00")
            mp_gst_dec = Decimal("0.00")
            platform_fee_total_dec = Decimal("0.00")

        order_items_data.append({
            "product_id": product.id,
            "product_name": product.name,
            "variant_id": order_request.variant_id,
            "category_id": product.category_id,
            "quantity": qty,
            "price": price,
            "size": order_request.size,
            "variant_attributes": None,
            "dealer_id": product.dealer_id,
            "tax_data": tax_res,
            "platform_fee": float(platform_fee_total_dec),
            "platform_fee_base": float(mp_base_dec),
            "platform_fee_gst": float(mp_gst_dec),
            "platform_fee_gst_rate": float(item_mp_disp_rate),
            "referral_commission_rate": product.referral_commission_rate,
            "return_window_days": getattr(product, "return_window_days", None),
            "is_returnable": getattr(product, "is_returnable", True),
            "is_exchangeable": getattr(product, "is_exchangeable", True),
        })
        stock_updates.append({
            "product_id": product.id,
            "variant_id": order_request.variant_id,
            "quantity": qty
        })
    else:
        # ── PATH A: CART CHECKOUT FLOW ──
        result = await db.execute(
            select(CartItemModel)
            .join(ProductModel, CartItemModel.product_id == ProductModel.id)
            .join(DealerModel, ProductModel.dealer_id == DealerModel.id)
            .where(
                CartItemModel.customer_id == customer_id,
                DealerModel.access_status == 'active',
                DealerModel.is_active == True, DealerModel.is_deleted == False,
                ProductModel.is_approved == True
            )
            .options(
                joinedload(CartItemModel.product).options(
                    joinedload(ProductModel.dealer).selectinload(DealerModel.state_rel),
                    selectinload(ProductModel.children).selectinload(ProductModel.children)
                ),
                joinedload(CartItemModel.variant).options(
                    joinedload(ProductModel.dealer).selectinload(DealerModel.state_rel)
                )
            )
        )
        cart_items = result.scalars().all()
        
        # Clean up any orphaned/unapproved/inactive cart items for this customer
        all_cart_ids_res = await db.execute(select(CartItemModel.id).where(CartItemModel.customer_id == customer_id))
        all_cart_ids = {row[0] for row in all_cart_ids_res.fetchall()}
        valid_cart_ids = {ci.id for ci in cart_items}
        invalid_cart_ids = list(all_cart_ids - valid_cart_ids)

        if invalid_cart_ids:
            await db.execute(delete(CartItemModel).where(CartItemModel.id.in_(invalid_cart_ids)))
            await db.flush()

        if not cart_items:
            raise HTTPException(status_code=400, detail="The items in your cart are no longer available. Please update your cart.")
        
        # Batch pre-fetch tax categories for all products in cart
        from models.tax import TaxCategory as TaxCategoryModel
        tax_category_ids = {ci.product.tax_category_id for ci in cart_items if ci.product and ci.product.tax_category_id}
        tax_categories_by_id = {}
        if tax_category_ids:
            tc_res = await db.execute(select(TaxCategoryModel).where(TaxCategoryModel.id.in_(tax_category_ids)))
            tax_categories_by_id = {tc.id: tc for tc in tc_res.scalars().all()}

        cart_prods_to_price = []
        for ci in cart_items:
            if ci.product: cart_prods_to_price.append(ci.product)
            if ci.variant: cart_prods_to_price.append(ci.variant)
        if cart_prods_to_price:
            await TaxService.apply_dynamic_product_pricing(db, cart_prods_to_price)

        for cart_item in cart_items:
            product = cart_item.product

            if not product:
                raise HTTPException(status_code=404, detail=f"Product {cart_item.product_id} not found")

            variant = cart_item.variant
            if cart_item.variant_id:
                if not variant:
                    variant = next((v for v in (product.children or []) if v.id == cart_item.variant_id), None)
                if not variant:
                    res = await db.execute(select(ProductModel).where(ProductModel.id == cart_item.variant_id))
                    variant = res.scalar_one_or_none()
                
                if not variant:
                     raise HTTPException(status_code=404, detail=f"Variant {cart_item.variant_id} not found")
                target_id = variant.id
            else:
                target_id = product.id

            from services.auction_service import AuctionService
            _, _, avail_stock = await AuctionService.get_available_uncommitted_inventory(
                db=db,
                product_id=target_id,
            )
            if avail_stock < cart_item.quantity:
                size_str = f" (Size: {variant.sizes[0]})" if (cart_item.variant_id and variant and variant.sizes) else ""
                raise HTTPException(
                    status_code=400,
                    detail=f"Not enough stock for {product.name}{size_str}. Available after auction reservations: {avail_stock}, requested: {cart_item.quantity}"
                )

            eff_product = variant if (variant and (variant.selling_price is not None or variant.mrp is not None or variant.dealer_price is not None)) else product
            price = float(eff_product.selling_price if eff_product.selling_price is not None else (eff_product.mrp or eff_product.dealer_price))
            line_total = price * cart_item.quantity
            total_amount += line_total

            d_id = eff_product.dealer_id or product.dealer_id
            if d_id:
                dealer_subtotals[d_id] = dealer_subtotals.get(d_id, 0.0) + line_total

            # Validate delivery address serviceability
            if shipping_address and shipping_address.pincode:
                from services.delivery_pricing_service import check_serviceability_full
                dest_lat = float(shipping_address.latitude) if getattr(shipping_address, 'latitude', None) else None
                dest_lon = float(shipping_address.longitude) if getattr(shipping_address, 'longitude', None) else None
                serv_res = await check_serviceability_full(
                    db=db,
                    pincode=shipping_address.pincode,
                    dealer_id=d_id,
                    product_id=product.id,
                    variant_id=cart_item.variant_id if getattr(cart_item, 'variant_id', None) else None,
                    quantity=cart_item.quantity,
                    lat=dest_lat,
                    long=dest_lon
                )
                if not serv_res.is_serviceable:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Item '{product.name}' cannot be delivered to PIN code {shipping_address.pincode}. {serv_res.message}"
                    )

            buyer_state = (shipping_address.state_rel.state_code if (shipping_address and shipping_address.state_rel) else None)
            seller_state = None
            if product.dealer:
                d_rel = product.dealer.__dict__.get("state_rel")
                seller_state = getattr(product.dealer, "state_code", None) or (getattr(d_rel, "state_code", None) if d_rel else None)
                if not seller_state and shipping_address and getattr(product.dealer, "state_id", None) and getattr(shipping_address, "state_id", None) == product.dealer.state_id:
                    seller_state = buyer_state
            buyer_state = str(buyer_state).strip().upper() if buyer_state else None
            seller_state = str(seller_state).strip().upper() if seller_state else None
            
            cached_tax_cat = tax_categories_by_id.get(product.tax_category_id) if product.tax_category_id else None
            tax_res = await TaxService.calculate_item_tax(
                db=db,
                base_price=price,
                qty=cart_item.quantity,
                product_id=product.id,
                buyer_state=buyer_state,
                seller_state=seller_state,
                product=product,
                tax_category=cached_tax_cat
            )
            
            taxable_base = Decimal(str(tax_res.get("taxable_amount", round(price * cart_item.quantity, 2))))
            mp_slab_item = match_slab_from_list(active_slabs, "marketplace", taxable_base)
            if mp_slab_item and mp_slab_item.customer_percentage:
                item_mp_disp_rate, item_mp_factor, item_mp_app = resolve_slab_gst_rate(
                    mp_slab_item.gst_type,
                    "marketplace",
                    marketplace_cfg
                )
                mp_base_dec = money_2dp(taxable_base * Decimal(str(mp_slab_item.customer_percentage)))
                mp_gst_dec = money_2dp(mp_base_dec * item_mp_factor) if item_mp_app else Decimal("0.00")
                platform_fee_total_dec = money_2dp(mp_base_dec + mp_gst_dec)
            else:
                item_mp_disp_rate = 0.0
                mp_base_dec = Decimal("0.00")
                mp_gst_dec = Decimal("0.00")
                platform_fee_total_dec = Decimal("0.00")

            order_items_data.append({
                "product_id": cart_item.product_id,
                "product_name": product.name,
                "variant_id": cart_item.variant_id,
                "category_id": product.category_id,
                "quantity": int(cart_item.quantity),
                "price": price,
                "size": cart_item.size,
                "variant_attributes": cart_item.variant_attributes,
                "dealer_id": d_id,
                "tax_data": tax_res,
                "platform_fee": float(platform_fee_total_dec),
                "platform_fee_base": float(mp_base_dec),
                "platform_fee_gst": float(mp_gst_dec),
                "platform_fee_gst_rate": float(item_mp_disp_rate),
                "referral_commission_rate": product.referral_commission_rate,
                "return_window_days": getattr(product, "return_window_days", None),
                "is_returnable": getattr(product, "is_returnable", True),
                "is_exchangeable": getattr(product, "is_exchangeable", True),
            })
            stock_updates.append({
                "product_id": product.id,
                "variant_id": cart_item.variant_id,
                "quantity": int(cart_item.quantity)
            })

    # ── Coupon Validation (Global & Dealer-Specific) ───────────────────────────
    coupon_code_str = order_request.coupon_code.strip().upper() if (order_request and order_request.coupon_code) else None
    applied_coupon = None
    total_discount_amount = 0.0

    if coupon_code_str:
        coupon_res = await db.execute(
            select(CouponModel).where(CouponModel.code == coupon_code_str)
        )
        coupon_obj = coupon_res.scalar_one_or_none()
        now = datetime.now(timezone.utc)

        if not coupon_obj or not coupon_obj.is_active:
            raise HTTPException(status_code=400, detail="Invalid or inactive coupon code")
        if now < coupon_obj.valid_from or now > coupon_obj.valid_until:
            raise HTTPException(status_code=400, detail="Coupon is expired or not yet valid")
        if coupon_obj.usage_limit and coupon_obj.current_usage >= coupon_obj.usage_limit:
            raise HTTPException(status_code=400, detail="Coupon usage limit reached")
        if total_amount < coupon_obj.min_order_value:
            raise HTTPException(status_code=400, detail=f"Minimum order value ₹{coupon_obj.min_order_value} required for this coupon")

        if coupon_obj.dealer_id:
            cart_product_ids = [item_data["product_id"] for item_data in order_items_data]
            dealer_check = await db.execute(
                select(ProductModel.id).where(
                    ProductModel.id.in_(cart_product_ids),
                    ProductModel.dealer_id == coupon_obj.dealer_id
                )
            )
            if not dealer_check.first():
                raise HTTPException(status_code=400, detail="Coupon is not valid for items in your cart")

        from models.coupon import DiscountType
        if coupon_obj.discount_type == DiscountType.PERCENTAGE:
            total_discount_amount = total_amount * (coupon_obj.discount_value / 100)
            if coupon_obj.max_discount_amount:
                total_discount_amount = min(total_discount_amount, coupon_obj.max_discount_amount)
        elif coupon_obj.discount_type == DiscountType.FIXED:
            total_discount_amount = min(coupon_obj.discount_value, total_amount)

        applied_coupon = coupon_obj

    if applied_coupon:
        await db.execute(
            update(CouponModel)
            .where(CouponModel.id == applied_coupon.id)
            .values(current_usage=CouponModel.current_usage + 1)
            .execution_options(synchronize_session=False)
        )

    # ── Delivery Charge Breakdown (Per-Item Logistics Slabs for Platform Delivery, Flat Fee for Self-Logistics) ──
    dealer_fees_map: dict[int, dict] = {}
    if dealer_subtotals:
        from services.delivery_pricing_service import (
            calculate_cart_delivery_pricing,
            calculate_item_logistics_delivery,
            DeliveryPricingConfigurationError,
        )
        dealers_res = await db.execute(
            select(DealerModel).where(DealerModel.id.in_(list(dealer_subtotals.keys())))
        )
        dealers_list = dealers_res.scalars().all()
        dealers_dict = {d.id: d for d in dealers_list}

        # Self-logistics dealers keep per-dealer flat delivery charge; platform-managed dealers use per-item slabs (no summation)
        self_logistics_shipments = []
        for dealer_obj in dealers_list:
            if getattr(dealer_obj, "is_delivery_self_logistics", False):
                dealer_gross = dealer_subtotals.get(dealer_obj.id, 0.0)
                dealer_taxable_subtotal = sum(
                    Decimal(str(it["tax_data"].get("taxable_amount", it["price"] * it["quantity"])))
                    for it in order_items_data if it["dealer_id"] == dealer_obj.id
                )
                if applied_coupon and applied_coupon.dealer_id:
                    dealer_disc = total_discount_amount if applied_coupon.dealer_id == dealer_obj.id else 0.0
                else:
                    dealer_disc = round((dealer_gross / total_amount) * total_discount_amount, 2) if total_amount > 0 else 0.0
                dealer_net = max(0.0, round(dealer_gross - dealer_disc, 2))
                disc_ratio = (float(dealer_taxable_subtotal) / dealer_gross) if dealer_gross > 0 else 1.0
                dealer_taxable_net = max(Decimal("0.00"), dealer_taxable_subtotal - Decimal(str(round(dealer_disc * disc_ratio, 2))))
                self_logistics_shipments.append({
                    "dealer": dealer_obj,
                    "subtotal": dealer_taxable_net,
                    "gross_subtotal": dealer_gross,
                    "net_subtotal": dealer_net,
                })

        if self_logistics_shipments:
            try:
                cart_delivery_res = await calculate_cart_delivery_pricing(
                    db=db,
                    dealer_shipments=self_logistics_shipments,
                    active_slabs=active_slabs,
                )
            except DeliveryPricingConfigurationError as dp_err:
                raise HTTPException(status_code=400, detail=str(dp_err))

            for ds in self_logistics_shipments:
                dealer_obj = ds["dealer"]
                shipment_res = cart_delivery_res.shipments.get(dealer_obj.id) or cart_delivery_res.shipments.get(str(dealer_obj.id))
                if not shipment_res:
                    continue
                base_del_dec = Decimal(str(round(float(shipment_res.delivery_charge), 2)))
                dealer_fees_map[dealer_obj.id] = {
                    "fee": base_del_dec,
                    "base_fee": base_del_dec,
                    "gst_fee": Decimal("0.00"),
                    "gst_rate": 0.0,
                    "total_dealer_subtotal": ds["gross_subtotal"],
                    "allocated_total": Decimal("0.00"),
                    "allocated_base": Decimal("0.00"),
                    "remaining_items_count": sum(1 for it in order_items_data if it["dealer_id"] == dealer_obj.id),
                    "slab_id": shipment_res.slab_id,
                    "applied_rate": float(shipment_res.applied_rate) if shipment_res.applied_rate is not None else None,
                }
                total_delivery_charge += float(base_del_dec)

        # Per-item marketplace fee (post-coupon) & logistics calculation for platform-managed dealers (no summation across items)
        for it in order_items_data:
            dealer_obj = dealers_dict.get(it["dealer_id"])
            it_sub = round(it["price"] * it["quantity"], 2)
            if total_amount > 0 and total_discount_amount > 0:
                if applied_coupon and applied_coupon.dealer_id:
                    it_coupon = round((it_sub / total_amount) * total_discount_amount, 2) if (dealer_obj and applied_coupon.dealer_id == dealer_obj.id) else 0.0
                else:
                    it_coupon = round((it_sub / total_amount) * total_discount_amount, 2)
            else:
                it_coupon = 0.0
            it_taxable_base = Decimal(str(it["tax_data"].get("taxable_amount", it_sub)))
            it_disc_factor = (Decimal(str(max(0.0, it_sub - it_coupon))) / Decimal(str(it_sub))) if it_sub > 0 else Decimal("1.0")
            it_net_taxable = Decimal(str(round(float(it_taxable_base * it_disc_factor), 2)))

            # Recompute customer Marketplace fee on post-coupon net taxable (matches delivery-preview)
            if total_discount_amount > 0:
                mp_slab_post = match_slab_from_list(active_slabs, "marketplace", it_net_taxable)
                if mp_slab_post and mp_slab_post.customer_percentage:
                    mp_disp_r, mp_fac, mp_app = resolve_slab_gst_rate(
                        mp_slab_post.gst_type,
                        "marketplace",
                        marketplace_cfg,
                        tax_categories=active_tax_cats,
                    )
                    mp_b = money_2dp(it_net_taxable * Decimal(str(mp_slab_post.customer_percentage)))
                    mp_g = money_2dp(mp_b * mp_fac) if mp_app else Decimal("0.00")
                    mp_t = money_2dp(mp_b + mp_g)
                else:
                    mp_disp_r = 0.0
                    mp_b = Decimal("0.00")
                    mp_g = Decimal("0.00")
                    mp_t = Decimal("0.00")
                it["platform_fee"] = float(mp_t)
                it["platform_fee_base"] = float(mp_b)
                it["platform_fee_gst"] = float(mp_g)
                it["platform_fee_gst_rate"] = float(mp_disp_r)

            if not dealer_obj or getattr(dealer_obj, "is_delivery_self_logistics", False):
                continue

            try:
                it_del_res = await calculate_item_logistics_delivery(
                    db=db,
                    dealer=dealer_obj,
                    item_net_taxable=it_net_taxable,
                    active_slabs=active_slabs,
                    active_tax_cats=active_tax_cats,
                    fallback_cfg=cust_ship_cfg or logistics_cfg,
                )
            except DeliveryPricingConfigurationError as dp_err:
                raise HTTPException(status_code=400, detail=str(dp_err))

            it["delivery_res"] = it_del_res
            total_delivery_charge += float(it_del_res["total_fee"])

    # Check total available stock across hubs in a single batched query (accounting for ring-fenced auction stock)
    if stock_updates:
        from models.inventory import ProductInventory
        from services.auction_service import AuctionService
        target_ids = list({u["variant_id"] if u["variant_id"] else u["product_id"] for u in stock_updates})
        inv_result = await db.execute(
            select(
                ProductInventory.product_id,
                func.coalesce(func.sum(ProductInventory.stock), 0)
            )
            .where(ProductInventory.product_id.in_(target_ids))
            .group_by(ProductInventory.product_id)
        )
        stock_map = {row[0]: row[1] for row in inv_result.all()}

        auc_committed_map = await AuctionService.get_committed_auction_stock_batch(
            db=db,
            product_ids=target_ids,
        )

        for update_data in stock_updates:
            target_id = update_data["variant_id"] if update_data["variant_id"] else update_data["product_id"]
            qty = update_data["quantity"]
            physical_stock = stock_map.get(target_id, 0)
            committed_stock = auc_committed_map.get(target_id, 0)
            available_stock = max(0, physical_stock - committed_stock)
            if available_stock < qty:
                raise HTTPException(
                    status_code=400,
                    detail=f"Not enough stock available to complete this order. Requested: {qty}, Available: {available_stock} (Physical: {physical_stock}, Reserved in auctions: {committed_stock})"
                )

    # ── Delivery Serviceability Verification ───────────────────────────────────
    if not (shipping_address and shipping_address.pincode and shipping_address.pincode.strip()):
        raise HTTPException(
            status_code=400,
            detail="A valid delivery address with a pincode is required to complete this order."
        )
    dest_pincode = shipping_address.pincode.strip()
    from services.delivery_pricing_service import check_serviceability_full
    dest_lat = float(shipping_address.latitude) if getattr(shipping_address, 'latitude', None) else None
    dest_lon = float(shipping_address.longitude) if getattr(shipping_address, 'longitude', None) else None

    for item in order_items_data:
        item_serv = await check_serviceability_full(
            db=db,
            pincode=dest_pincode,
            dealer_id=item.get("dealer_id"),
            product_id=item.get("product_id"),
            variant_id=item.get("variant_id"),
            quantity=item.get("quantity", 1),
            lat=dest_lat,
            long=dest_lon,
        )
        if not item_serv.is_serviceable:
            prod_name = item.get("product_name") or f"Product #{item.get('product_id')}"
            raise HTTPException(
                status_code=400,
                detail=f"Sorry, {prod_name} cannot be delivered to PIN code {dest_pincode}. {item_serv.message}"
            )

    # ── Wallet Deduction ───────────────────────────────────────────────────────
    total_wallet_discount = 0.0
    if order_request and order_request.use_wallet:
        from models.referral import CustomerWallet
        w_res = await db.execute(select(CustomerWallet).where(CustomerWallet.customer_id == customer_id))
        wallet_obj = w_res.scalar_one_or_none()
        if wallet_obj and wallet_obj.available_balance > 0:
            max_payable = max(0.0, round(total_amount - total_discount_amount + total_delivery_charge, 2))
            total_wallet_discount = round(min(wallet_obj.available_balance, max_payable), 2)
            if order_request.wallet_amount is not None and order_request.wallet_amount > 0:
                total_wallet_discount = round(min(total_wallet_discount, float(order_request.wallet_amount)), 2)
            if total_wallet_discount > 0:
                wallet_obj.available_balance = round(max(0.0, wallet_obj.available_balance - total_wallet_discount), 2)
                wallet_obj.available_amount = wallet_obj.available_balance
                wallet_obj.available_points = round(wallet_obj.available_amount * 100.0, 2)
                wallet_obj.redeemed_amount = round(getattr(wallet_obj, 'redeemed_amount', 0.0) + total_wallet_discount, 2)
                wallet_obj.redeemed_points = round(getattr(wallet_obj, 'redeemed_points', 0.0) + (total_wallet_discount * 100.0), 2)
                wallet_obj.updated_at = datetime.utcnow()
                db.add(wallet_obj)

    # ── Create Separate Orders Per Item ────────────────────────────────────────
    from sqlalchemy import insert as sql_insert
    created_order_ids = []
    created_order_items_list = []
    
    for item_data in order_items_data:
        item_subtotal = round(item_data["price"] * item_data["quantity"], 2)
        
        item_discount = 0.0
        if total_amount > 0:
            item_discount = round((item_subtotal / total_amount) * total_discount_amount, 2)
            
        item_wallet_discount = 0.0
        if total_amount > 0 and total_wallet_discount > 0:
            item_wallet_discount = round((item_subtotal / total_amount) * total_wallet_discount, 2)
            
        item_delivery = 0.0
        item_delivery_base = 0.0
        item_delivery_gst = 0.0
        item_del_res = item_data.get("delivery_res")
        dealer_info = dealer_fees_map.get(item_data["dealer_id"])
        if item_del_res is not None:
            item_delivery = float(item_del_res["total_fee"])
            item_delivery_base = float(item_del_res["base_fee"])
            item_delivery_gst = float(item_del_res["gst_fee"])
        elif dealer_info and dealer_info.get("fee", Decimal("0.00")) > Decimal("0.00") and dealer_info.get("total_dealer_subtotal", 0.0) > 0:
            shipment_fee_total = dealer_info["fee"]
            shipment_fee_base = dealer_info["base_fee"]
            dealer_sub = Decimal(str(dealer_info["total_dealer_subtotal"]))
            rem_items = dealer_info.get("remaining_items_count", 1)
            alloc_total = dealer_info.get("allocated_total", Decimal("0.00"))
            alloc_base = dealer_info.get("allocated_base", Decimal("0.00"))

            if rem_items <= 1:
                item_del_total_dec = money_2dp(shipment_fee_total - alloc_total)
                item_del_base_dec = money_2dp(shipment_fee_base - alloc_base)
            else:
                ratio = Decimal(str(item_subtotal)) / dealer_sub
                item_del_total_dec = money_2dp(shipment_fee_total * ratio)
                item_del_base_dec = money_2dp(shipment_fee_base * ratio)
                alloc_total += item_del_total_dec
                alloc_base += item_del_base_dec
                dealer_info["allocated_total"] = alloc_total
                dealer_info["allocated_base"] = alloc_base
            dealer_info["remaining_items_count"] = rem_items - 1
            item_del_gst_dec = item_del_total_dec - item_del_base_dec
            item_delivery = float(item_del_total_dec)
            item_delivery_base = float(item_del_base_dec)
            item_delivery_gst = float(item_del_gst_dec)
            
        total_item_discount = round(item_discount + item_wallet_discount, 2)
        final_item_total = round(max(0.0, item_subtotal - total_item_discount) + item_delivery + item_data["platform_fee"], 2)
        
        tax_data = item_data["tax_data"]
        
        order_result = await db.execute(
            sql_insert(OrderModel).values(
                customer_id=customer_id,
                subtotal=item_subtotal,
                order_number=generate_order_number(),
                discount_amount=total_item_discount,
                wallet_amount_used=item_wallet_discount,
                delivery_charge=item_delivery,
                total_amount=final_item_total,
                status=OrderStatus.ORDER_PLACED.value,
                coupon_id=applied_coupon.id if applied_coupon else None,
                coupon_code=applied_coupon.code if applied_coupon else None,
                payment_method=order_request.payment_method if order_request else "COD",
                shipping_address_id=order_request.address_id if order_request else None,
                tax_amount=tax_data["total_tax"],
                cgst_amount=tax_data["cgst_amount"],
                sgst_amount=tax_data["sgst_amount"],
                igst_amount=tax_data["igst_amount"],
                is_inter_state=tax_data["is_inter_state"],
                billing_address_id=order_request.billing_address_id if order_request else None,
                platform_fee_amount=item_data["platform_fee"]
            ).returning(OrderModel.id)
        )
        new_order_id = order_result.scalar_one()
        created_order_ids.append(new_order_id)
        
        if item_wallet_discount > 0:
            from models.referral import WalletTransaction, WalletTransactionType, CommissionStatus
            points_debit = round(item_wallet_discount * 100.0, 2)
            await db.execute(
                sql_insert(WalletTransaction).values(
                    customer_id=customer_id,
                    points=points_debit,
                    amount=item_wallet_discount,
                    transaction_type=WalletTransactionType.DEBIT,
                    status=CommissionStatus.CREDITED,
                    description=f"Redeemed wallet balance for Order #{new_order_id}",
                    order_id=new_order_id
                )
            )
        
        # Compute transaction-time billing slab snapshot values using pre-fetched slabs and configurations (post-coupon, pre-wallet)
        taxable_item_base = Decimal(str(tax_data.get("taxable_amount", item_subtotal)))
        disc_factor = (Decimal(str(max(0.0, item_subtotal - item_discount))) / Decimal(str(item_subtotal))) if item_subtotal > 0 else Decimal("1.0")
        net_taxable_val = Decimal(str(round(float(taxable_item_base * disc_factor), 2)))

        mp_slab = match_slab_from_list(active_slabs, "marketplace", net_taxable_val)
        mkt_slab = match_slab_from_list(active_slabs, "marketing", net_taxable_val)
        log_slab = match_slab_from_list(active_slabs, "logistics", net_taxable_val)

        eff_mp_disp_rate, eff_mp_factor, _ = resolve_slab_gst_rate(mp_slab.gst_type if mp_slab else None, "marketplace", marketplace_cfg, tax_categories=active_tax_cats)
        eff_mkt_disp_rate, eff_mkt_factor, _ = resolve_slab_gst_rate(mkt_slab.gst_type if mkt_slab else None, "marketing", marketing_cfg, tax_categories=active_tax_cats)
        eff_log_disp_rate, eff_log_factor, _ = resolve_slab_gst_rate(log_slab.gst_type if log_slab else None, "logistics", logistics_cfg, tax_categories=active_tax_cats)

        mp_dealer_rate = float(mp_slab.dealer_percentage) if (mp_slab and mp_slab.dealer_percentage is not None) else 0.0
        snap_mp_dealer = round(float(net_taxable_val * Decimal(str(mp_dealer_rate))), 2)
        snap_mp_gst_amount = round(float(Decimal(str(snap_mp_dealer)) * eff_mp_factor), 2)

        mkt_dealer_rate = float(mkt_slab.dealer_percentage) if (mkt_slab and mkt_slab.dealer_percentage is not None) else 0.0
        snap_mkt_dealer = round(float(net_taxable_val * Decimal(str(mkt_dealer_rate))), 2)
        snap_mkt_gst_amount = round(float(Decimal(str(snap_mkt_dealer)) * eff_mkt_factor), 2)

        log_dealer_rate = float(log_slab.dealer_percentage) if (log_slab and log_slab.dealer_percentage is not None) else 0.0
        snap_log_dealer = round(float(net_taxable_val * Decimal(str(log_dealer_rate))), 2)
        snap_log_gst_amount = round(float(Decimal(str(snap_log_dealer)) * eff_log_factor), 2)

        snap_mp_cust_base = item_data["platform_fee_base"]
        snap_mp_cust_total = item_data["platform_fee"]
        snap_mp_cust_gst = item_data["platform_fee_gst"]
        snap_mp_gst_rate = item_data["platform_fee_gst_rate"]

        mp_cust_rate = float(mp_slab.customer_percentage) if (mp_slab and mp_slab.customer_percentage is not None) else None
        snap_mkt_cust = round(float(net_taxable_val * Decimal(str(mkt_slab.customer_percentage))), 2) if (mkt_slab and mkt_slab.customer_percentage) else 0.0
        mkt_cust_rate = float(mkt_slab.customer_percentage) if (mkt_slab and mkt_slab.customer_percentage is not None) else None
        snap_log_cust = item_delivery_base
        snap_log_cust_gst = item_delivery_gst
        if item_del_res is not None:
            log_cust_rate = item_del_res["applied_rate"]
            log_cust_slab_id = item_del_res["slab_id"]
            log_cust_gst_rate = item_del_res["gst_rate"]
        elif dealer_info:
            log_cust_rate = dealer_info.get("applied_rate")
            log_cust_slab_id = dealer_info.get("slab_id")
            log_cust_gst_rate = dealer_info.get("gst_rate", eff_log_disp_rate)
        else:
            log_cust_rate = float(log_slab.customer_percentage) if (log_slab and log_slab.customer_percentage is not None) else None
            log_cust_slab_id = log_slab.id if log_slab else None
            log_cust_gst_rate = eff_log_disp_rate

        dealer_obj = dealers_dict.get(item_data["dealer_id"])
        item_del_type = "own_rider" if (dealer_obj and dealer_obj.is_delivery_self_logistics) else "logistics"

        item_result = await db.execute(
            sql_insert(OrderItemModel).values(
                order_id=new_order_id,
                product_id=item_data["product_id"],
                variant_id=item_data.get("variant_id"),
                quantity=item_data["quantity"],
                price=item_data["price"],
                size=item_data.get("size"),
                variant_attributes=item_data.get("variant_attributes"),
                status="order_placed",
                tax_amount=tax_data["total_tax"],
                cgst_rate=tax_data["cgst_rate"],
                sgst_rate=tax_data["sgst_rate"],
                igst_rate=tax_data["igst_rate"],
                cgst_amount=tax_data["cgst_amount"],
                sgst_amount=tax_data["sgst_amount"],
                igst_amount=tax_data["igst_amount"],
                platform_fee=snap_mp_cust_total,
                marketplace_customer_charge=snap_mp_cust_base,
                marketplace_dealer_fee=snap_mp_dealer,
                marketplace_dealer_rate=mp_dealer_rate if mp_slab else None,
                marketplace_customer_rate=mp_cust_rate,
                marketplace_slab_id=mp_slab.id if mp_slab else None,
                marketplace_fee_gst_rate=snap_mp_gst_rate,
                marketplace_fee_gst_amount=snap_mp_gst_amount,
                marketing_fee_amount=snap_mkt_dealer,
                marketing_customer_charge=snap_mkt_cust,
                marketing_dealer_rate=mkt_dealer_rate if mkt_slab else None,
                marketing_customer_rate=mkt_cust_rate,
                marketing_slab_id=mkt_slab.id if mkt_slab else None,
                marketing_fee_gst_rate=eff_mkt_disp_rate,
                marketing_fee_gst_amount=snap_mkt_gst_amount,
                logistics_charge_amount=snap_log_dealer,
                logistics_customer_charge=snap_log_cust,
                logistics_dealer_rate=log_dealer_rate if log_slab else None,
                logistics_customer_rate=log_cust_rate,
                logistics_slab_id=log_cust_slab_id,
                logistics_fee_gst_rate=eff_log_disp_rate,
                logistics_fee_gst_amount=snap_log_gst_amount,
                customer_delivery_gst_rate=log_cust_gst_rate,
                customer_delivery_gst_amount=snap_log_cust_gst,
                delivery_type=item_del_type,
                return_window_days=item_data.get("return_window_days"),
                is_returnable=item_data.get("is_returnable"),
                is_exchangeable=item_data.get("is_exchangeable"),
            ).returning(OrderItemModel.id)
        )
        new_item_id = item_result.scalar_one()
        created_order_items_list.append((new_order_id, new_item_id, item_data))

        source = "tax_category_id" if tax_data.get("tax_category_id") else "Legacy tax_rule_id fallback"
        prod_name = item_data.get('product_name', '')
        gst_logger.info(
            "[Checkout][GST] Order: %s | Product ID: %s | Product Name: %s | GST Slab: %s%% | Source: %s | CGST: %s%% | SGST: %s%% | IGST: %s%% | Tax Amount: ₹%s",
            new_order_id,
            item_data['product_id'],
            prod_name,
            tax_data['cgst_rate'] + tax_data['sgst_rate'] if not tax_data['is_inter_state'] else tax_data['igst_rate'],
            source,
            tax_data['cgst_rate'],
            tax_data['sgst_rate'],
            tax_data['igst_rate'],
            tax_data['total_tax']
        )
        gst_logger.info(
            "[Order Snapshot] Order: %s | Order Item: %s | Product ID: %s | Product Name: %s | CGST: %s%% | SGST: %s%% | IGST: %s%% | Tax Amount: ₹%s | Source: %s",
            new_order_id, new_item_id,
            item_data['product_id'],
            prod_name,
            tax_data['cgst_rate'], tax_data['sgst_rate'], tax_data['igst_rate'],
            tax_data['total_tax'],
            source
        )
        
        await TaxService.create_order_invoice_with_retry(
            db=db,
            order_id=new_order_id,
            dealer_id=item_data["dealer_id"],
            total_amount=final_item_total,
            tax_amount=tax_data["total_tax"]
        )
        
        if tax_data["tax_category_id"]:
            await db.execute(
                sql_insert(TaxLedger).values(
                    order_id=new_order_id,
                    order_item_id=new_item_id,
                    tax_category_id=tax_data["tax_category_id"],
                    taxable_amount=tax_data["taxable_amount"],
                    cgst_amount=tax_data["cgst_amount"],
                    sgst_amount=tax_data["sgst_amount"],
                    igst_amount=tax_data["igst_amount"],
                    total_tax=tax_data["total_tax"]
                )
            )

    try:
        from models.referral import (
            CustomerReferralProfile,
            ReferralOrderCommission,
            ReferralItemCommission,
            CommissionStatus
        )
        res_ref = await db.execute(
            select(CustomerReferralProfile).where(CustomerReferralProfile.customer_id == customer_id)
        )
        ref_profile = res_ref.scalar_one_or_none()
        if ref_profile and ref_profile.referred_by_id:
            cats_res = await db.execute(select(CategoryModel))
            cats_map = {c.id: (c.referral_commission_rate if c.referral_commission_rate is not None else 2.0) for c in cats_res.scalars().all()}
            for ord_id, itm_id, itm_data in created_order_items_list:
                cat_id = itm_data.get("category_id")
                prod_rate = itm_data.get("referral_commission_rate")
                if prod_rate is not None:
                    rate_pct = float(prod_rate)
                else:
                    rate_pct = cats_map.get(cat_id, 2.0)
                item_total = itm_data["price"] * itm_data["quantity"]
                comm_amt = round(item_total * (rate_pct / 100.0), 2)
                if comm_amt > 0:
                    ord_comm = ReferralOrderCommission(
                        referrer_id=ref_profile.referred_by_id,
                        referee_id=customer_id,
                        order_id=ord_id,
                        total_commission_amount=comm_amt,
                        status=CommissionStatus.PENDING
                    )
                    db.add(ord_comm)
                    await db.flush()
                    item_comm = ReferralItemCommission(
                        order_commission_id=ord_comm.id,
                        order_item_id=itm_id,
                        category_id=cat_id,
                        item_price=item_total,
                        applied_rate_percent=rate_pct,
                        commission_amount=comm_amt,
                        status=CommissionStatus.PENDING
                    )
                    db.add(item_comm)
    except Exception as e:
        print(f"DEBUG: Referral commission creation error: {e}")

    # Clear cart only for normal Cart Checkout (Path A)
    if not (order_request and order_request.is_buy_now):
        await db.execute(
            delete(CartItemModel).where(CartItemModel.customer_id == customer_id)
        )
    
    await db.commit()

    background_tasks.add_task(
        EmailService.send_order_confirmation,
        to_email=user_email,
        order_data={"ids": created_order_ids, "total": total_amount}
    )

    try:
        from services.notification import AppNotificationService
        from models import NotificationType
        for order_id in created_order_ids:
             await AppNotificationService.create_notification(
                 db,
                 customer_id=customer_id,
                 type=NotificationType.ORDER_PLACED,
                 title="Order Placed!",
                 message=f"Your order ID {order_id} has been placed successfully. Thank you for shopping!"
             )
        await db.commit()
    except Exception as e:
        print(f"Error sending in-app notification: {e}")
    
    res = await db.execute(
        select(OrderModel)
        .where(OrderModel.id.in_(created_order_ids))
        .options(
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).options(
                joinedload(ProductModel.dealer),
                selectinload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            selectinload(OrderModel.items).joinedload(OrderItemModel.hub),
            selectinload(OrderModel.returns),
            selectinload(OrderModel.shipping_address).selectinload(AddressModel.state_rel),
            selectinload(OrderModel.billing_address).selectinload(AddressModel.state_rel)
        )
        .order_by(OrderModel.created_at.desc())
    )
    return res.scalars().all()

@router.post("/orders/{order_id}/checkout", response_model=list, tags=["orders"])
async def checkout_pending_order(
    order_id: int,
    order_request: OrderRequest,
    background_tasks: BackgroundTasks,
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Checkout an existing pending order (e.g. from an auction win)"""
    result = await db.execute(
        select(OrderModel)
        .where(OrderModel.id == order_id, OrderModel.customer_id == current_user.id)
        .options(selectinload(OrderModel.items))
    )
    order = result.scalar_one_or_none()
    
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
        
    if order.status != OrderStatus.PENDING:
        raise HTTPException(status_code=400, detail="Order is not in pending status")
        
    if order_request.address_id:
        order.shipping_address_id = order_request.address_id
    if order_request.billing_address_id:
        order.billing_address_id = order_request.billing_address_id
    if order_request.payment_method:
        order.payment_method = order_request.payment_method
        
    order.status = OrderStatus.ORDER_PLACED.value
    await db.commit()
    
    res = await db.execute(
        select(OrderModel)
        .where(OrderModel.id == order_id)
        .options(
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).options(
                joinedload(ProductModel.dealer),
                selectinload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            selectinload(OrderModel.items).joinedload(OrderItemModel.hub),
            selectinload(OrderModel.returns),
            selectinload(OrderModel.shipping_address).selectinload(AddressModel.state_rel),
            selectinload(OrderModel.billing_address).selectinload(AddressModel.state_rel)
        )
    )
    return [res.scalar_one()]

@router.get("/orders", response_model=List[Order], tags=["orders"])
async def get_orders(
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Get all orders for current user"""
    result = await db.execute(
        select(OrderModel)
        .where(OrderModel.customer_id == current_user.id)
        .options(
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).options(
                joinedload(ProductModel.dealer),
                selectinload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            selectinload(OrderModel.items).joinedload(OrderItemModel.hub),
            selectinload(OrderModel.returns),
            selectinload(OrderModel.shipping_address).selectinload(AddressModel.state_rel),
            selectinload(OrderModel.billing_address).selectinload(AddressModel.state_rel)
        )
        .order_by(OrderModel.created_at.desc())
    )
    return result.scalars().all()

@router.get("/orders/{order_id}", response_model=Order, tags=["orders"])
async def get_order(
    order_id: int,
    current_user: CustomerUser = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Get specific order details"""
    result = await db.execute(
        select(OrderModel)
        .where(OrderModel.id == order_id, OrderModel.customer_id == current_user.id)
        .options(
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).options(
                joinedload(ProductModel.dealer),
                selectinload(ProductModel.category).selectinload(CategoryModel.attributes),
                selectinload(ProductModel.children).selectinload(ProductModel.children)
            ),
            selectinload(OrderModel.items).joinedload(OrderItemModel.hub),
            selectinload(OrderModel.returns),
            selectinload(OrderModel.shipping_address).selectinload(AddressModel.state_rel),
            selectinload(OrderModel.billing_address).selectinload(AddressModel.state_rel)
        )
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@router.get("/orders/{order_id}/invoice", tags=["orders"])
async def download_order_invoice(
    order_id: int,
    current_user: Any = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Generate and download order invoice PDF (authorized buyer, seller, or admin only)"""
    from models.dealer import Dealer as DealerModel
    from models.partner import Partner as PartnerModel
    from models.user import UserRole
    from types import SimpleNamespace

    result = await db.execute(
        select(OrderModel)
        .where(OrderModel.id == order_id)
        .options(
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).joinedload(ProductModel.dealer),
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).joinedload(ProductModel.partner),
            selectinload(OrderModel.items).joinedload(OrderItemModel.product).joinedload(ProductModel.brand),
            selectinload(OrderModel.items).joinedload(OrderItemModel.hub),
            selectinload(OrderModel.invoices),
            joinedload(OrderModel.shipping_address).joinedload(AddressModel.state_rel),
            joinedload(OrderModel.billing_address).joinedload(AddressModel.state_rel),
            joinedload(OrderModel.buyer_dealer),
        )
    )
    order = result.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    # Strict Authorization Check
    is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
    authorized = False
    if is_customer:
        authorized = (order.customer_id == current_user.id)
    else:
        if current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
            authorized = True
        elif order.partner_id and current_user.partner_id == order.partner_id:
            authorized = True
        else:
            d_res = await db.execute(select(DealerModel).where(DealerModel.user_id == current_user.id))
            caller_dealer = d_res.scalar_one_or_none()
            if caller_dealer:
                if order.buyer_dealer_id == caller_dealer.id:
                    authorized = True
                elif any(it.product and it.product.dealer_id == caller_dealer.id for it in order.items):
                    authorized = True
                elif any(it.hub and it.hub.dealer_id == caller_dealer.id for it in order.items):
                    authorized = True
    if not authorized:
        raise HTTPException(status_code=403, detail="Not authorized to download this invoice")

    # Enforce that customer order invoice is only generated once marked packed (or later) by the dealer
    if not getattr(order, "is_auction_order", False):
        packed_or_later = {
            "packed", "ready_for_dispatch", "at_hub", "dispatched", "shipped",
            "in_transit", "out_for_delivery", "delivered", "completed",
            "return_requested", "return_approved", "returned", "exchange_requested", "exchanged",
        }
        order_st = str(getattr(order.status, "value", order.status) or "").lower()
        item_statuses = [str(getattr(it.status, "value", it.status) or "").lower() for it in (order.items or [])]
        if order_st not in packed_or_later and not any(st in packed_or_later for st in item_statuses):
            raise HTTPException(
                status_code=400,
                detail="Invoice is generated only after the item is marked as packed by the dealer."
            )

    dealer = None
    if order.items and order.items[0].product:
        dealer = order.items[0].product.dealer

    # For Type A Partner-to-Dealer orders, construct seller adapter from Partner
    seller_obj = dealer
    if not seller_obj and order.partner_id:
        p_res = await db.execute(select(PartnerModel).where(PartnerModel.id == order.partner_id))
        partner_obj = p_res.scalar_one_or_none()
        if partner_obj:
            seller_obj = SimpleNamespace(
                business_name=partner_obj.partner_name,
                business_address=partner_obj.address or "Central Platform Warehouse",
                city=partner_obj.city or "",
                pincode=partner_obj.pincode or "",
                pan_number="",
                gst_number=partner_obj.tax_id or "",
            )

    # For Type A buyer (Dealer), construct buyer address fallback from buyer_dealer if no shipping_address
    ship_addr = order.shipping_address
    bill_addr = order.billing_address or order.shipping_address
    if not ship_addr and order.buyer_dealer:
        bd = order.buyer_dealer
        ship_addr = SimpleNamespace(
            full_name=bd.business_name,
            address_line1=bd.business_address or "",
            address_line2=f"GSTIN: {bd.gst_number}" if bd.gst_number else "",
            city=bd.city or "",
            pincode=bd.pincode or "",
        )
        bill_addr = ship_addr

    invoice = order.invoices[0] if order.invoices else None
    if not invoice:
        if getattr(order, "is_auction_order", False):
            raise HTTPException(
                status_code=400,
                detail="Auction GST invoice is not yet generated. It will be generated once the seller marks the order as PACKED.",
            )
        from services.tax_service import TaxService
        invoice = OrderInvoiceModel(
            order_id=order.id,
            dealer_id=dealer.id if dealer else None,
            partner_id=order.partner_id,
            invoice_number=await TaxService.generate_tax_invoice_number(db),
            taxable_amount=getattr(order, 'subtotal', 0.0) or 0.0,
            cgst_amount=getattr(order, 'cgst_amount', 0.0) or 0.0,
            sgst_amount=getattr(order, 'sgst_amount', 0.0) or 0.0,
            igst_amount=getattr(order, 'igst_amount', 0.0) or 0.0,
            total_tax=getattr(order, 'tax_amount', 0.0) or 0.0,
            tax_amount=getattr(order, 'tax_amount', 0.0) or 0.0,
            total_amount=getattr(order, 'total_amount', 0.0) or 0.0,
            pdf_url=None
        )
        db.add(invoice)
        await db.commit()
        await db.refresh(invoice)

    mkt_sac = "998314"
    mktg_sac = "998314"
    log_sac = "996812"
    try:
        from models.billing_slab import BillingSlab
        res_mkt = await db.execute(select(BillingSlab.sac_hsn_code).where(BillingSlab.category_key == 'marketplace', BillingSlab.is_active == True, BillingSlab.sac_hsn_code.isnot(None)).limit(1))
        found_mkt = res_mkt.scalars().first()
        if found_mkt: mkt_sac = found_mkt

        res_mktg = await db.execute(select(BillingSlab.sac_hsn_code).where(BillingSlab.category_key == 'marketing', BillingSlab.is_active == True, BillingSlab.sac_hsn_code.isnot(None)).limit(1))
        found_mktg = res_mktg.scalars().first()
        if found_mktg: mktg_sac = found_mktg

        res_log = await db.execute(select(BillingSlab.sac_hsn_code).where(BillingSlab.category_key == 'logistics', BillingSlab.is_active == True, BillingSlab.sac_hsn_code.isnot(None)).limit(1))
        found_log = res_log.scalars().first()
        if found_log: log_sac = found_log
    except Exception as e:
        logger.warning(f"Error resolving SAC codes for invoice PDF: {e}")

    partner_obj = None
    try:
        target_partner_id = getattr(order, 'partner_id', None) or (getattr(seller_obj, 'partner_id', None) if seller_obj else None)
        if target_partner_id:
            from models.partner import Partner as PartnerModel
            p_res = await db.execute(select(PartnerModel).where(PartnerModel.id == target_partner_id))
            partner_obj = p_res.scalar_one_or_none()
    except Exception as e:
        logger.warning(f"Error loading partner for invoice PDF: {e}")

    from services.invoice_pdf import generate_invoice_pdf
    pdf_buffer = generate_invoice_pdf(
        invoice=invoice,
        dealer=seller_obj,
        order=order,
        order_items=order.items,
        billing_address=bill_addr,
        shipping_address=ship_addr,
        marketplace_sac=mkt_sac,
        marketing_sac=mktg_sac,
        logistics_sac=log_sac,
        partner=partner_obj
    )

    pdf_bytes = pdf_buffer.getvalue()
    filename = f"Invoice_{order.order_number or order.id}.pdf"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition"
        }
    )
