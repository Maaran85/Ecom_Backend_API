"""
Inventory Management Router - Stock Alerts, Movement History, Bulk Updates
"""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status, Query, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, or_, func
from datetime import datetime
from typing import Optional, List
from uuid import UUID

from core.database import get_db
from core.permissions import get_current_active_user, require_admin, require_partner_or_admin
from models import User, Product, StockAlert, StockMovement, MovementType
from models.user import UserRole
from schemas.inventory import (
    StockAlertCreate, StockAlertUpdate, StockAlert as StockAlertSchema,
    StockMovementResponse, BulkStockUpdateRequest, BulkStockUpdateResponse,
    HubStockAdd, PartnerStockInRequest, PartnerStockInResponse,
    PartnerProductStockResponse, PartnerMovementItem, PartnerAuthorizedHubOption
)
from services.notification import EmailService
from models.hub import DeliveryHub
from models.inventory import ProductInventory

router = APIRouter()

# ==================== STOCK ALERTS ====================

@router.post("/admin/stock-alerts", response_model=StockAlertSchema, status_code=status.HTTP_201_CREATED)
async def create_stock_alert(
    alert_data: StockAlertCreate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Create low stock alert for a product (admin only)"""
    
    # Check if product exists
    product_result = await db.execute(select(Product).where(Product.id == alert_data.product_id))
    product = product_result.scalar_one_or_none()
    
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found"
        )
    
    # Check if alert already exists
    existing_result = await db.execute(
        select(StockAlert).where(StockAlert.product_id == alert_data.product_id)
    )
    existing = existing_result.scalar_one_or_none()
    
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Stock alert already exists for this product"
        )
    
    # Create alert
    stock_alert = StockAlert(**alert_data.model_dump())
    db.add(stock_alert)
    await db.commit()
    await db.refresh(stock_alert)
    
    return stock_alert

@router.get("/admin/stock-alerts", response_model=List[StockAlertSchema])
async def get_stock_alerts(
    is_active: Optional[bool] = None,
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Get all stock alerts (admin only)"""
    
    query = select(StockAlert)
    
    if is_active is not None:
        query = query.where(StockAlert.is_active == is_active)
    
    query = query.offset(skip).limit(limit)
    result = await db.execute(query)
    alerts = result.scalars().all()
    
    return alerts

@router.get("/admin/stock-alerts/triggered", response_model=List[dict])
async def get_triggered_alerts(
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Get products that have triggered stock alerts (admin only)"""
    from sqlalchemy.orm import selectinload
    
    # Get all active alerts
    alerts_result = await db.execute(
        select(StockAlert)
        .where(StockAlert.is_active == True)
        .options(selectinload(StockAlert.product))
    )
    alerts = alerts_result.scalars().all()
    
    triggered = []
    for alert in alerts:
        # Product is already eagerly loaded
        product = alert.product
        
        if product and product.stock < alert.threshold:
            triggered.append({
                "alert_id": alert.id,
                "product_id": product.id,
                "product_name": product.name,
                "current_stock": product.stock,
                "threshold": alert.threshold,
                "last_alerted_at": alert.last_alerted_at
            })
    
    return triggered

@router.put("/admin/stock-alerts/{alert_id}", response_model=StockAlertSchema)
async def update_stock_alert(
    alert_id: int,
    alert_data: StockAlertUpdate,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Update stock alert (admin only)"""
    
    result = await db.execute(select(StockAlert).where(StockAlert.id == alert_id))
    alert = result.scalar_one_or_none()
    
    if not alert:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stock alert not found"
        )
    
    # Update fields
    update_data = alert_data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(alert, field, value)
    
    await db.commit()
    await db.refresh(alert)
    
    return alert

@router.delete("/admin/stock-alerts/{alert_id}")
async def delete_stock_alert(
    alert_id: int,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Delete stock alert (admin only)"""
    
    result = await db.execute(select(StockAlert).where(StockAlert.id == alert_id))
    alert = result.scalar_one_or_none()
    
    if not alert:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stock alert not found"
        )
    
    await db.delete(alert)
    await db.commit()
    
    return {"message": "Stock alert deleted successfully"}

# ==================== STOCK MOVEMENT HISTORY ====================

@router.get("/admin/products/{product_id}/stock-history", response_model=List[StockMovementResponse])
async def get_product_stock_history(
    product_id: UUID,
    movement_type: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Get stock movement history for a product (admin only)"""
    
    query = select(StockMovement).where(StockMovement.product_id == product_id)
    
    if movement_type:
        try:
            query = query.where(StockMovement.movement_type == MovementType(movement_type))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid movement type: {movement_type}"
            )
    
    query = query.order_by(StockMovement.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    movements = result.scalars().all()
    
    return movements

@router.get("/admin/stock-movements", response_model=List[StockMovementResponse])
async def get_all_stock_movements(
    movement_type: Optional[str] = None,
    product_id: Optional[UUID] = None,
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Get all stock movements with filters (admin only)"""
    
    query = select(StockMovement)
    
    if movement_type:
        try:
            query = query.where(StockMovement.movement_type == MovementType(movement_type))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid movement type: {movement_type}"
            )
    
    if product_id:
        query = query.where(StockMovement.product_id == product_id)
    
    query = query.order_by(StockMovement.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    movements = result.scalars().all()
    
    return movements

# ==================== BULK STOCK UPDATE ====================

@router.post("/admin/products/bulk-stock-update", response_model=BulkStockUpdateResponse)
async def bulk_stock_update(
    update_data: BulkStockUpdateRequest,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Bulk update product stock (admin only)"""
    
    success_count = 0
    failed_count = 0
    results = []
    
    for item in update_data.updates:
        try:
            # Get product
            product_result = await db.execute(select(Product).where(Product.id == item.product_id))
            product = product_result.scalar_one_or_none()
            
            if not product:
                failed_count += 1
                results.append({
                    "product_id": item.product_id,
                    "success": False,
                    "error": "Product not found"
                })
                continue
            
            # Record stock movement
            stock_before = product.stock
            stock_after = item.quantity
            quantity_change = stock_after - stock_before
            
            movement = StockMovement(
                product_id=product.id,
                movement_type=MovementType.RESTOCK if quantity_change > 0 else MovementType.ADJUSTMENT,
                quantity=quantity_change,
                stock_before=stock_before,
                stock_after=stock_after,
                user_id=current_user.id,
                notes=item.notes or "Bulk stock update"
            )
            db.add(movement)
            
            # Find an inventory record or create one for hub 1 (default hub)
            hub_inv = await db.execute(select(ProductInventory).where(ProductInventory.product_id == product.id).limit(1))
            inv = hub_inv.scalar_one_or_none()
            if inv:
                inv.stock += quantity_change
            else:
                new_inv = ProductInventory(hub_id=1, product_id=product.id, stock=stock_after)
                db.add(new_inv)
            success_count += 1
            results.append({
                "product_id": item.product_id,
                "product_name": product.name,
                "success": True,
                "stock_before": stock_before,
                "stock_after": stock_after,
                "change": quantity_change
            })
            
        except Exception as e:
            failed_count += 1
            results.append({
                "product_id": item.product_id,
                "success": False,
                "error": str(e)
            })
    
    await db.commit()
    
    return BulkStockUpdateResponse(
        success_count=success_count,
        failed_count=failed_count,
        results=results
    )

@router.post("/inventory/hub/add-stock", status_code=status.HTTP_200_OK)
async def add_hub_stock(
    data: HubStockAdd,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db)
):
    """Hub User adding stock to their hub"""
    
    # Verify current user is a hub manager
    hub_res = await db.execute(select(DeliveryHub).where(DeliveryHub.user_id == current_user.id))
    hub = hub_res.scalar_one_or_none()
    if not hub:
        raise HTTPException(status_code=403, detail="Not authorized as Hub User")

    # Verify product exists
    prod_res = await db.execute(select(Product).where(Product.id == data.product_id))
    product = prod_res.scalar_one_or_none()
    if not product:
         raise HTTPException(status_code=404, detail="Product not found")

    # Update or create ProductInventory
    inv_res = await db.execute(
        select(ProductInventory).where(ProductInventory.hub_id == hub.id, ProductInventory.product_id == data.product_id)
    )
    hub_inv = inv_res.scalar_one_or_none()

    stock_before = hub_inv.stock if hub_inv else 0
    stock_after = stock_before + data.quantity

    if not hub_inv:
        hub_inv = ProductInventory(hub_id=hub.id, product_id=data.product_id, stock=stock_after)
        db.add(hub_inv)
    else:
        hub_inv.stock = stock_after

    # Log movement
    movement = StockMovement(
        product_id=data.product_id,
        movement_type=MovementType.RESTOCK,
        quantity=data.quantity,
        stock_before=stock_before,
        stock_after=stock_after,
        hub_id=hub.id,
        user_id=current_user.id,
        notes="Hub User added inventory"
    )
    db.add(movement)
    await db.commit()
    return {"message": "Stock added successfully", "new_stock": stock_after}

@router.post("/inventory/run-checks", status_code=status.HTTP_200_OK)
async def run_inventory_checks(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Manually trigger low stock checks and send email alerts.
    In production, this could be called by a cron job system.
    """
    # 1. Get all active alerts
    alerts_result = await db.execute(select(StockAlert).where(StockAlert.is_active == True))
    alerts = alerts_result.scalars().all()
    
    if not alerts:
        return {"message": "No active stock alerts configured"}
    
    # 2. Check stock levels
    alerts_triggered = []
    
    # Group by owner (Dealer/Admin) to send consolidated emails
    # Since we don't have easy owner lookup on product without join, let's join.
    # Actually Product has dealer_id. If None, it's Admin.
    
    # We need to fetch product info for each alert
    # Optimization: Fetch all products involved in alerts
    product_ids = [a.product_id for a in alerts]
    products_result = await db.execute(select(Product).where(Product.id.in_(product_ids)))
    products_map = {p.id: p for p in products_result.scalars().all()}
    
    # Prepare data for emails
    # Map: OwnerEmail -> List[ProductData]
    notifications_map = {}
    
    # helper for admin email
    admin_result = await db.execute(select(User).where(User.role == "admin").limit(1)) # Simplification: Just send to first admin or configured email
    admin_user = admin_result.scalar_one_or_none()
    admin_email = admin_user.email if admin_user else "admin@example.com"
    
    for alert in alerts:
        product = products_map.get(alert.product_id)
        if not product:
            continue
            
        if product.stock < alert.threshold:
            # Alert Triggered!
            
            # Determine Owner Email
            owner_email = admin_email
            if product.dealer_id:
                # Fetch dealer user email
                # This could be N+1 if many dealers. Accepted for now or use join above.
                # Let's do a quick fetch
                from models import Dealer
                dealer_result = await db.execute(
                    select(User.email)
                    .join(Dealer, User.id == Dealer.user_id)
                    .where(Dealer.id == product.dealer_id)
                )
                dealer_email = dealer_result.scalar_one_or_none()
                if dealer_email:
                    owner_email = dealer_email
            
            # Add to map
            if owner_email not in notifications_map:
                notifications_map[owner_email] = []
            
            notifications_map[owner_email].append({
                "name": product.name,
                "stock": product.stock,
                "threshold": alert.threshold
            })
            
            # Update last_alerted_at
            alert.last_alerted_at = datetime.utcnow()
            alerts_triggered.append(f"{product.name} (Stock: {product.stock})")
    
    await db.commit()
    
    # 3. Send Emails
    for email, items in notifications_map.items():
        background_tasks.add_task(
            EmailService.send_low_stock_alert,
            to_email=email,
            products=items
        )
            
    return {
        "message": f"Checks completed. Triggered {len(alerts_triggered)} alerts.",
        "details": alerts_triggered
    }


# ==================== PARTNER INVENTORY & STOCK-IN ====================

@router.get("/inventory/partner/hubs", response_model=List[PartnerAuthorizedHubOption])
async def get_partner_authorized_hubs(
    partner_id: Optional[int] = Query(None, description="Partner ID (admin only)"),
    current_user: User = Depends(require_partner_or_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Get authorized destination/fulfillment delivery hubs for the partner organization.
    Authorized hubs include:
    1. Hubs directly owned/designated by this partner (hub.partner_id == partner_id)
    2. Hubs belonging to dealers affiliated with this partner (dealer.partner_id == partner_id)
    3. Platform central hubs (hub.dealer_id is None and hub.partner_id is None)
    """
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.ADMIN_USER]
    resolved_partner_id = None
    if is_admin:
        resolved_partner_id = partner_id
    else:
        resolved_partner_id = current_user.partner_id

    if resolved_partner_id is not None:
        from models.dealer import Dealer
        query = (
            select(DeliveryHub)
            .outerjoin(Dealer, DeliveryHub.dealer_id == Dealer.id)
            .where(
                DeliveryHub.is_active == True,
                or_(
                    DeliveryHub.partner_id == resolved_partner_id,
                    Dealer.partner_id == resolved_partner_id,
                    and_(DeliveryHub.dealer_id.is_(None), DeliveryHub.partner_id.is_(None))
                )
            )
        )
    else:
        query = select(DeliveryHub).where(DeliveryHub.is_active == True)

    query = query.order_by(DeliveryHub.is_primary.desc(), DeliveryHub.name.asc())
    res = await db.execute(query)
    hubs = res.scalars().all()

    return [
        PartnerAuthorizedHubOption(
            id=h.id,
            name=h.name,
            city=h.city,
            state=h.state,
            pincode=h.pincode,
            address=h.address,
            is_active=h.is_active,
            partner_id=h.partner_id,
            dealer_id=h.dealer_id,
            is_direct_partner_hub=bool(h.partner_id and h.partner_id == resolved_partner_id),
            is_primary=bool(getattr(h, 'is_primary', False)),
            facility_code=f"HUB-WH-{h.id}",
        )
        for h in hubs
    ]


@router.get("/inventory/partner/canonical-warehouse", response_model=PartnerAuthorizedHubOption)
async def get_canonical_warehouse(
    current_user: User = Depends(require_partner_or_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Get the canonical MuliKart Central Auction Warehouse.
    ADMIN uses this single warehouse for all platform product stock-in and Type A auctions.
    """
    from core.platform_resolver import get_or_create_canonical_central_warehouse
    hub = await get_or_create_canonical_central_warehouse(db)
    return PartnerAuthorizedHubOption(
        id=hub.id,
        name=hub.name,
        city=hub.city,
        state=hub.state,
        pincode=hub.pincode,
        address=hub.address,
        is_active=hub.is_active,
        partner_id=hub.partner_id,
        dealer_id=hub.dealer_id,
        is_direct_partner_hub=False,
        is_primary=bool(getattr(hub, 'is_primary', False)),
        facility_code=f"HUB-WH-{hub.id}",
    )


@router.post("/inventory/partner/stock-in", response_model=PartnerStockInResponse, status_code=status.HTTP_200_OK)
async def partner_stock_in(
    data: PartnerStockInRequest,
    current_user: User = Depends(require_partner_or_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Partner or authorized Admin performs stock-in for an approved Partner-owned product at an authorized Hub.
    - Validates strictly positive quantity (> 0)
    - Verifies product exists, is approved, and belongs to the authenticated/specified partner
    - Verifies destination hub exists, is active, and is authorized for this partner
    - Atomically updates ProductInventory with row-level locks
    - Records an auditable StockMovement
    """
    if data.quantity <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Quantity must be strictly greater than zero."
        )

    # 1. Resolve partner identity
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.ADMIN_USER]
    resolved_partner_id: Optional[int] = None

    if not is_admin:
        resolved_partner_id = current_user.partner_id
        if not resolved_partner_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is not associated with an active partner organization."
            )
        if data.partner_id and data.partner_id != resolved_partner_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot stock-in on behalf of another partner organization."
            )
    else:
        resolved_partner_id = data.partner_id

    # 2. Product verification
    p_res = await db.execute(
        select(Product).where(Product.id == data.product_id, Product.is_deleted == False)
    )
    product = p_res.scalar_one_or_none()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found."
        )

    if product.partner_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This product is a Dealer-owned product. Use showroom inventory endpoints for dealer products."
        )

    if resolved_partner_id is None and is_admin:
        resolved_partner_id = product.partner_id

    if product.partner_id != resolved_partner_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Product does not belong to this partner organization."
        )

    if not product.is_approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot stock-in unapproved product. Product must be approved first."
        )

    # 3. Hub verification
    from core.platform_resolver import (
        get_or_create_canonical_mulikart_partner,
        get_or_create_canonical_central_warehouse,
    )
    canonical_partner = await get_or_create_canonical_mulikart_partner(db)
    is_mulikart_product = (product.partner_id == canonical_partner.id)

    if is_mulikart_product:
        # Enforce canonical Central Auction Warehouse for all MuliKart platform products
        canonical_hub = await get_or_create_canonical_central_warehouse(db)
        if data.hub_id and data.hub_id != canonical_hub.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"MuliKart platform products must be stocked into the canonical Central Auction Warehouse #{canonical_hub.id} ('{canonical_hub.name}'). Hub #{data.hub_id} is not permitted."
            )
        hub = canonical_hub
    else:
        h_res = await db.execute(
            select(DeliveryHub).where(DeliveryHub.id == data.hub_id)
        )
        hub = h_res.scalar_one_or_none()
        if not hub or not hub.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Delivery hub #{data.hub_id} not found or inactive."
            )

        # Check hub authorization
        if hub.partner_id is not None and hub.partner_id != resolved_partner_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Delivery hub is not authorized for this partner organization."
            )
        if hub.dealer_id is not None:
            from models.dealer import Dealer
            d_res = await db.execute(select(Dealer).where(Dealer.id == hub.dealer_id))
            dealer = d_res.scalar_one_or_none()
            if dealer and dealer.partner_id is not None and dealer.partner_id != resolved_partner_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Delivery hub belongs to a dealer affiliated with another partner organization."
                )

    # 4. Atomic ProductInventory update with row lock
    inv_res = await db.execute(
        select(ProductInventory)
        .where(ProductInventory.product_id == product.id, ProductInventory.hub_id == hub.id)
        .with_for_update()
    )
    inv = inv_res.scalar_one_or_none()

    stock_before = inv.stock if inv else 0
    stock_after = stock_before + data.quantity

    if not inv:
        inv = ProductInventory(
            product_id=product.id,
            hub_id=hub.id,
            stock=stock_after
        )
        db.add(inv)
    else:
        inv.stock = stock_after

    product.stock = (product.stock or 0) + data.quantity

    # 5. Audit Trail StockMovement
    movement = StockMovement(
        product_id=product.id,
        hub_id=hub.id,
        movement_type=MovementType.RESTOCK,
        quantity=data.quantity,
        stock_before=stock_before,
        stock_after=stock_after,
        reference_type=data.reference_type or "partner_stock_in",
        reference_id=int(data.reference_id) if (data.reference_id and str(data.reference_id).isdigit()) else None,
        notes=data.notes or f"Partner stock-in by user #{current_user.id} ({current_user.email})",
        user_id=current_user.id,
    )
    db.add(movement)
    await db.commit()
    await db.refresh(movement)

    return PartnerStockInResponse(
        success=True,
        message="Stock received and updated successfully.",
        product_id=product.id,
        product_name=product.name,
        hub_id=hub.id,
        hub_name=hub.name,
        quantity_added=data.quantity,
        stock_before=stock_before,
        stock_after=stock_after,
        movement_id=movement.id,
        created_at=movement.created_at or datetime.now()
    )


@router.get("/inventory/partner/product-stock", response_model=PartnerProductStockResponse)
async def get_partner_product_stock(
    product_id: UUID = Query(..., description="Product ID"),
    hub_id: Optional[int] = Query(None, description="Optional Hub ID"),
    current_user: User = Depends(require_partner_or_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Get live physical, committed (auction ring-fenced), and uncommitted available stock
    for a Partner-owned product, optionally filtered by Hub.
    """
    from services.auction_service import AuctionService

    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.ADMIN_USER]
    resolved_partner_id = current_user.partner_id if not is_admin else None

    # Verify product
    p_res = await db.execute(
        select(Product).where(Product.id == product_id, Product.is_deleted == False)
    )
    product = p_res.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found.")

    if not is_admin and product.partner_id != resolved_partner_id:
        raise HTTPException(status_code=403, detail="Product does not belong to your partner organization.")

    physical_stock, committed_stock, available_stock = await AuctionService.get_available_uncommitted_inventory(
        db=db,
        product_id=product.id,
        hub_id=hub_id,
        for_update=False
    )

    hub_name = None
    if hub_id is not None:
        h_res = await db.execute(select(DeliveryHub.name).where(DeliveryHub.id == hub_id))
        hub_name = h_res.scalar_one_or_none()

    # Get breakdown across all hubs holding stock
    all_inv_res = await db.execute(
        select(ProductInventory, DeliveryHub.name)
        .join(DeliveryHub, ProductInventory.hub_id == DeliveryHub.id)
        .where(ProductInventory.product_id == product.id)
    )
    breakdown = []
    for inv_row, h_name in all_inv_res.all():
        h_committed = await AuctionService.get_committed_auction_stock(db, product.id, hub_id=inv_row.hub_id)
        breakdown.append({
            "hub_id": inv_row.hub_id,
            "hub_name": h_name,
            "physical_stock": inv_row.stock,
            "committed_stock": h_committed,
            "available_stock": max(0, inv_row.stock - h_committed)
        })

    return PartnerProductStockResponse(
        product_id=product.id,
        product_name=product.name,
        hub_id=hub_id,
        hub_name=hub_name,
        physical_stock=physical_stock,
        committed_stock=committed_stock,
        available_stock=available_stock,
        hub_breakdown=breakdown
    )


@router.get("/inventory/partner/movements", response_model=List[PartnerMovementItem])
async def get_partner_stock_movements(
    product_id: Optional[UUID] = Query(None, description="Optional filter by product"),
    hub_id: Optional[int] = Query(None, description="Optional filter by hub"),
    limit: int = Query(50, ge=1, le=100),
    skip: int = Query(0, ge=0),
    current_user: User = Depends(require_partner_or_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Get stock movement history for partner-owned products.
    """
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.ADMIN_USER]
    resolved_partner_id = current_user.partner_id if not is_admin else None

    query = (
        select(StockMovement, Product.name.label("product_name"), DeliveryHub.name.label("hub_name"))
        .join(Product, StockMovement.product_id == Product.id)
        .outerjoin(DeliveryHub, StockMovement.hub_id == DeliveryHub.id)
        .where(Product.is_deleted == False)
    )

    if not is_admin and resolved_partner_id:
        query = query.where(Product.partner_id == resolved_partner_id)

    if product_id:
        query = query.where(StockMovement.product_id == product_id)
    if hub_id:
        query = query.where(StockMovement.hub_id == hub_id)

    query = query.order_by(StockMovement.created_at.desc()).offset(skip).limit(limit)

    res = await db.execute(query)
    rows = res.all()

    movements = []
    for mv, p_name, h_name in rows:
        m_type_val = mv.movement_type.value if hasattr(mv.movement_type, "value") else str(mv.movement_type)
        movements.append(PartnerMovementItem(
            id=mv.id,
            product_id=mv.product_id,
            product_name=p_name,
            hub_id=mv.hub_id,
            hub_name=h_name,
            movement_type=m_type_val,
            quantity=mv.quantity,
            stock_before=mv.stock_before,
            stock_after=mv.stock_after,
            reference_type=mv.reference_type,
            notes=mv.notes,
            created_at=mv.created_at or datetime.now()
        ))

    return movements
