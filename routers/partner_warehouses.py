import logging
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy import func, update, and_, or_

from core.database import get_db
from models.user import User, UserRole
from models.partner import Partner
from models.hub import DeliveryHub
from models.inventory import ProductInventory
from models.auction import Auction, AuctionStatus, AuctionWinner, WinnerPaymentStatus
from schemas.partner_warehouse import (
    PartnerWarehouseCreate,
    PartnerWarehouseUpdate,
    PartnerWarehouseResponse,
    PartnerWarehouseDetailResponse,
)
from core.permissions import get_current_active_user, require_partner_or_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/partner/warehouses", tags=["partner-warehouses"])


async def require_partner_or_super_admin(current_user: User = Depends(get_current_active_user)) -> User:
    """
    Requires user to be partner staff (with assigned partner_id), or platform ADMIN / SUPER_ADMIN.
    Platform ADMIN and SUPER_ADMIN manage platform-level auction warehouses.
    Partner staff manage their own organization's warehouses.
    """
    is_partner = current_user.role in [
        UserRole.PARTNER_CATALOG_MANAGER,
        UserRole.PARTNER_HELPDESK_MANAGER,
        UserRole.PARTNER_SUPPORT_MANAGER,
        UserRole.PARTNER_BACKOFFICE,
        UserRole.PARTNER_FINANCE_SPECIALIST,
        UserRole.PARTNER_LOGISTICS_SPECIALIST,
        UserRole.PARTNER_TECH_SUPPORT,
        UserRole.PARTNER_HELPDESK_OPERATOR,
        UserRole.PARTNER_HELPDESK_SUPERVISOR,
    ] or bool(current_user.partner_id)
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.ADMIN_USER]

    if not (is_partner or is_admin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Partner staff or Admin access required.",
        )
    return current_user


async def resolve_effective_partner_id_async(
    db: AsyncSession,
    current_user: User,
    requested_partner_id: Optional[int] = None,
) -> Optional[int]:
    """
    Resolves the effective partner_id:
    - SUPER_ADMIN: if requested_partner_id is provided, scopes to that Partner (oversight);
      otherwise returns None (Platform Central Warehouse scope).
    - ADMIN / ADMIN_USER (Partner): always resolves their own Partner identity via
      resolve_admin_partner_id (never returning None / platform scope).
    - Partner staff: returns current_user.partner_id (strict tenant boundary).
    """
    from fastapi.params import Query as QueryType
    if isinstance(requested_partner_id, QueryType):
        requested_partner_id = requested_partner_id.default

    if current_user.role == UserRole.SUPER_ADMIN:
        return requested_partner_id

    if current_user.role in [UserRole.ADMIN, UserRole.ADMIN_USER]:
        from core.platform_resolver import resolve_admin_partner_id
        own_partner_id = await resolve_admin_partner_id(db, current_user)
        if requested_partner_id is not None and requested_partner_id != own_partner_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admins cannot manage warehouses belonging to another partner organization.",
            )
        return own_partner_id

    if not current_user.partner_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User is not associated with an active partner organization.",
        )
    if requested_partner_id is not None and requested_partner_id != current_user.partner_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Partners cannot manage warehouses belonging to another partner organization.",
        )
    return current_user.partner_id


def resolve_effective_partner_id(current_user: User, requested_partner_id: Optional[int] = None) -> Optional[int]:
    """Synchronous helper kept for backwards compatibility."""
    from fastapi.params import Query as QueryType
    if isinstance(requested_partner_id, QueryType):
        requested_partner_id = requested_partner_id.default
    if current_user.role == UserRole.SUPER_ADMIN:
        return requested_partner_id
    if current_user.partner_id:
        return current_user.partner_id
    return None


@router.post("", response_model=PartnerWarehouseResponse, status_code=status.HTTP_201_CREATED)
async def create_partner_warehouse(
    payload: PartnerWarehouseCreate,
    request: Request,
    partner_id: Optional[int] = Query(None, description="Partner ID (Super Admin oversight only)"),
    current_user: User = Depends(require_partner_or_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Creates a new physical warehouse for the authenticated Partner Organization.
    - Automatically sets partner_id from authenticated context (ignoring tampering).
    - Ensures dealer_id is NULL and is_showroom is False.
    - Automatically sets is_primary = True if this is the Partner's first active warehouse.
    - Transactionally safe.
    """
    effective_partner_id = await resolve_effective_partner_id_async(db, current_user, partner_id)

    # 1. Verify Partner organization exists and is active (if partner-scoped)
    if effective_partner_id is not None:
        p_res = await db.execute(select(Partner).where(Partner.id == effective_partner_id))
        partner = p_res.scalar_one_or_none()
        if not partner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Partner organization not found.")
        if not partner.is_active:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Partner organization is inactive.")

    # 2. Location validation if state_id / country_id provided
    if payload.state_id and payload.country_id:
        from models.location import State as StateModel
        st_res = await db.execute(
            select(StateModel).where(
                StateModel.id == payload.state_id,
                StateModel.country_id == payload.country_id,
            )
        )
        if not st_res.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid state for the selected country.",
            )

    # 3. Check if Partner currently has any active primary warehouse
    partner_filter = (
        DeliveryHub.partner_id == effective_partner_id
        if effective_partner_id is not None
        else DeliveryHub.partner_id.is_(None)
    )
    prim_res = await db.execute(
        select(DeliveryHub.id).where(
            partner_filter,
            DeliveryHub.dealer_id.is_(None),
            DeliveryHub.is_active == True,
            DeliveryHub.is_primary == True,
        )
    )
    existing_primary = prim_res.scalar_one_or_none()

    # Rule: If partner/platform has no active primary warehouse, make this first one primary automatically
    should_be_primary = existing_primary is None

    warehouse = DeliveryHub(
        partner_id=effective_partner_id,
        dealer_id=None,
        name=payload.name,
        address=payload.address,
        city=payload.city,
        state=payload.state,
        pincode=payload.pincode,
        state_id=payload.state_id,
        country_id=payload.country_id,
        lat_long=payload.lat_long,
        contact_person=payload.contact_person,
        phone=payload.phone,
        emergency_phone=payload.emergency_phone,
        operating_hours=payload.operating_hours,
        capacity=payload.capacity,
        notes=payload.notes,
        hub_type="Warehouse",
        is_showroom=False,
        is_active=True,
        is_primary=should_be_primary,
        created_by=current_user.id,
        updated_by=current_user.id,
    )

    db.add(warehouse)
    await db.commit()
    await db.refresh(warehouse)

    logger.info(
        f"Scope #{effective_partner_id if effective_partner_id is not None else 'Platform'} created warehouse #{warehouse.id} ({warehouse.name}), is_primary={warehouse.is_primary}"
    )

    return warehouse


@router.get("", response_model=List[PartnerWarehouseResponse])
async def list_partner_warehouses(
    partner_id: Optional[int] = Query(None, description="Partner ID (Super Admin oversight only)"),
    include_inactive: bool = Query(False, description="Include deactivated warehouses"),
    current_user: User = Depends(require_partner_or_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Lists all warehouses belonging strictly to the authenticated Partner Organization or Platform.
    Does not include Dealer-affiliated hubs.
    """
    effective_partner_id = await resolve_effective_partner_id_async(db, current_user, partner_id)

    partner_filter = (
        DeliveryHub.partner_id == effective_partner_id
        if effective_partner_id is not None
        else DeliveryHub.partner_id.is_(None)
    )
    filters = [
        partner_filter,
        DeliveryHub.dealer_id.is_(None),
    ]
    if not include_inactive:
        filters.append(DeliveryHub.is_active == True)

    query = (
        select(DeliveryHub)
        .where(*filters)
        .order_by(DeliveryHub.is_primary.desc(), DeliveryHub.name.asc())
    )
    res = await db.execute(query)
    warehouses = res.scalars().all()

    # Enrich with stored SKU and total physical stock metrics
    enriched = []
    for wh in warehouses:
        stock_res = await db.execute(
            select(
                func.coalesce(func.count(ProductInventory.id), 0),
                func.coalesce(func.sum(ProductInventory.stock), 0),
            ).where(ProductInventory.hub_id == wh.id)
        )
        skus_count, total_units = stock_res.one()

        resp_obj = PartnerWarehouseResponse.model_validate(wh)
        resp_obj.stored_skus_count = int(skus_count)
        resp_obj.total_physical_stock = int(total_units or 0)
        enriched.append(resp_obj)

    return enriched


@router.get("/{hub_id}", response_model=PartnerWarehouseDetailResponse)
async def get_partner_warehouse_detail(
    hub_id: int,
    partner_id: Optional[int] = Query(None, description="Partner ID (Super Admin oversight only)"),
    current_user: User = Depends(require_partner_or_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns full details for a specific warehouse owned by the authenticated Partner or Platform.
    Prevents cross-tenant access.
    """
    effective_partner_id = await resolve_effective_partner_id_async(db, current_user, partner_id)

    partner_filter = (
        DeliveryHub.partner_id == effective_partner_id
        if effective_partner_id is not None
        else DeliveryHub.partner_id.is_(None)
    )
    res = await db.execute(
        select(DeliveryHub).where(
            DeliveryHub.id == hub_id,
            partner_filter,
            DeliveryHub.dealer_id.is_(None),
        )
    )
    warehouse = res.scalar_one_or_none()
    if not warehouse:
        scope_name = f"partner organization #{effective_partner_id}" if effective_partner_id is not None else "platform"
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Warehouse #{hub_id} not found under your {scope_name}.",
        )

    stock_res = await db.execute(
        select(
            func.coalesce(func.count(ProductInventory.id), 0),
            func.coalesce(func.sum(ProductInventory.stock), 0),
        ).where(ProductInventory.hub_id == warehouse.id)
    )
    skus_count, total_units = stock_res.one()

    resp_obj = PartnerWarehouseDetailResponse.model_validate(warehouse)
    resp_obj.stored_skus_count = int(skus_count)
    resp_obj.total_physical_stock = int(total_units or 0)
    return resp_obj


@router.put("/{hub_id}", response_model=PartnerWarehouseResponse)
async def update_partner_warehouse(
    hub_id: int,
    payload: PartnerWarehouseUpdate,
    partner_id: Optional[int] = Query(None, description="Partner ID (Super Admin oversight only)"),
    current_user: User = Depends(require_partner_or_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Updates warehouse metadata (facility name, address, contact, operating hours).
    Strictly forbids altering partner_id, dealer_id, or is_primary.
    """
    effective_partner_id = await resolve_effective_partner_id_async(db, current_user, partner_id)

    partner_filter = (
        DeliveryHub.partner_id == effective_partner_id
        if effective_partner_id is not None
        else DeliveryHub.partner_id.is_(None)
    )
    res = await db.execute(
        select(DeliveryHub).where(
            DeliveryHub.id == hub_id,
            partner_filter,
            DeliveryHub.dealer_id.is_(None),
        )
    )
    warehouse = res.scalar_one_or_none()
    if not warehouse:
        scope_name = f"partner organization #{effective_partner_id}" if effective_partner_id is not None else "platform"
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Warehouse #{hub_id} not found under your {scope_name}.",
        )

    # Validate state/country linkage if both updated
    target_state_id = payload.state_id if payload.state_id is not None else warehouse.state_id
    target_country_id = payload.country_id if payload.country_id is not None else warehouse.country_id
    if target_state_id and target_country_id:
        from models.location import State as StateModel
        st_res = await db.execute(
            select(StateModel).where(
                StateModel.id == target_state_id,
                StateModel.country_id == target_country_id,
            )
        )
        if not st_res.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid state for the selected country.",
            )

    update_dict = payload.model_dump(exclude_unset=True)
    for field, val in update_dict.items():
        if hasattr(warehouse, field):
            setattr(warehouse, field, val)

    warehouse.updated_by = current_user.id
    await db.commit()
    await db.refresh(warehouse)

    return warehouse


@router.post("/{hub_id}/set-primary", response_model=PartnerWarehouseResponse)
async def set_primary_partner_warehouse(
    hub_id: int,
    partner_id: Optional[int] = Query(None, description="Partner ID (Super Admin oversight only)"),
    current_user: User = Depends(require_partner_or_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Designates a warehouse as the single active primary warehouse for the Partner or Platform.
    - Must belong to the authenticated partner or platform.
    - Must be active.
    - Atomically demotes existing primary and sets new primary within a single transaction.
    """
    effective_partner_id = await resolve_effective_partner_id_async(db, current_user, partner_id)

    partner_filter = (
        DeliveryHub.partner_id == effective_partner_id
        if effective_partner_id is not None
        else DeliveryHub.partner_id.is_(None)
    )

    # 1. Fetch target warehouse with row-lock to prevent concurrent races
    target_res = await db.execute(
        select(DeliveryHub)
        .where(
            DeliveryHub.id == hub_id,
            partner_filter,
            DeliveryHub.dealer_id.is_(None),
        )
        .with_for_update()
    )
    warehouse = target_res.scalar_one_or_none()
    if not warehouse:
        scope_name = f"partner organization #{effective_partner_id}" if effective_partner_id is not None else "platform"
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Warehouse #{hub_id} not found under your {scope_name}.",
        )

    if not warehouse.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot designate an inactive warehouse as primary. Activate the warehouse first.",
        )

    if warehouse.is_primary:
        # Already primary, no-op
        return warehouse

    # 2. Reset existing primary warehouse for this partner/platform
    await db.execute(
        update(DeliveryHub)
        .where(
            partner_filter,
            DeliveryHub.dealer_id.is_(None),
            DeliveryHub.is_primary == True,
        )
        .values(is_primary=False, updated_by=current_user.id)
    )

    # 3. Promote target warehouse to primary
    warehouse.is_primary = True
    warehouse.updated_by = current_user.id

    await db.commit()
    await db.refresh(warehouse)

    logger.info(
        f"Scope #{effective_partner_id if effective_partner_id is not None else 'Platform'} updated primary warehouse to #{warehouse.id} ({warehouse.name})"
    )

    return warehouse


@router.delete("/{hub_id}", response_model=dict)
async def soft_delete_partner_warehouse(
    hub_id: int,
    replacement_primary_hub_id: Optional[int] = Query(
        None, description="Mandatory replacement if deactivating the primary warehouse when other active warehouses exist"
    ),
    partner_id: Optional[int] = Query(None, description="Partner ID (Super Admin oversight only)"),
    current_user: User = Depends(require_partner_or_super_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Soft-deactivates (is_active = False) a Partner or Platform warehouse with strict safeguards:
    - Never physically drops database records.
    - Rejects if any physical stock remains in ProductInventory (> 0).
    - Rejects if any active or published auctions currently reserve stock from this hub.
    - If deactivating the primary warehouse:
      - If other active warehouses exist, requires or atomically selects a replacement primary.
      - If it is the sole active warehouse, resets is_primary = False.
    """
    effective_partner_id = await resolve_effective_partner_id_async(db, current_user, partner_id)

    partner_filter = (
        DeliveryHub.partner_id == effective_partner_id
        if effective_partner_id is not None
        else DeliveryHub.partner_id.is_(None)
    )

    # 1. Fetch target warehouse
    res = await db.execute(
        select(DeliveryHub).where(
            DeliveryHub.id == hub_id,
            partner_filter,
            DeliveryHub.dealer_id.is_(None),
        ).with_for_update()
    )
    warehouse = res.scalar_one_or_none()
    if not warehouse:
        scope_name = f"partner organization #{effective_partner_id}" if effective_partner_id is not None else "platform"
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Warehouse #{hub_id} not found under your {scope_name}.",
        )

    if not warehouse.is_active:
        return {"message": "Warehouse is already deactivated.", "hub_id": hub_id}

    # 2. Safeguard A: Check for remaining physical stock
    stock_res = await db.execute(
        select(func.coalesce(func.sum(ProductInventory.stock), 0)).where(
            ProductInventory.hub_id == warehouse.id
        )
    )
    total_physical = int(stock_res.scalar() or 0)
    if total_physical > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot deactivate warehouse #{hub_id}: {total_physical} physical units remain in inventory. "
                   f"Please transfer or write off remaining stock before deactivating.",
        )

    # 3. Safeguard B: Check for active or published auction commitments
    active_auc_res = await db.execute(
        select(Auction.id, Auction.title).where(
            Auction.hub_id == warehouse.id,
            Auction.status.in_([AuctionStatus.PUBLISHED, AuctionStatus.ACTIVE]),
        )
    )
    active_auctions = active_auc_res.all()
    if active_auctions:
        auction_names = ", ".join([f"#{a[0]} ({a[1]})" for a in active_auctions[:3]])
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot deactivate warehouse #{hub_id}: Active or published auctions are ring-fenced here: {auction_names}.",
        )

    # 4. Safeguard C: Check for pending winner order fulfillment
    pending_winner_res = await db.execute(
        select(func.count(AuctionWinner.id))
        .select_from(Auction)
        .join(AuctionWinner, AuctionWinner.auction_id == Auction.id)
        .where(
            Auction.hub_id == warehouse.id,
            Auction.status == AuctionStatus.CLOSED,
            AuctionWinner.order_id.is_(None),
            AuctionWinner.is_defaulted == False,
            AuctionWinner.payment_status.in_([
                WinnerPaymentStatus.PENDING,
                WinnerPaymentStatus.PARTIALLY_PAID,
                WinnerPaymentStatus.PAID,
            ]),
        )
    )
    pending_settlements = int(pending_winner_res.scalar() or 0)
    if pending_settlements > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot deactivate warehouse #{hub_id}: {pending_settlements} pending auction winner settlements await fulfillment.",
        )

    # 5. Primary Warehouse Replacement Logic
    was_primary = warehouse.is_primary
    if was_primary:
        # Check other active warehouses for this partner/platform
        other_active_res = await db.execute(
            select(DeliveryHub)
            .where(
                partner_filter,
                DeliveryHub.dealer_id.is_(None),
                DeliveryHub.id != warehouse.id,
                DeliveryHub.is_active == True,
            )
            .order_by(DeliveryHub.created_at.asc())
        )
        other_active_hubs = other_active_res.scalars().all()

        target_replacement_hub = None

        if other_active_hubs:
            if len(other_active_hubs) == 1:
                # Exactly one other active warehouse exists: it may automatically become primary or use explicit replacement
                if replacement_primary_hub_id:
                    if replacement_primary_hub_id != other_active_hubs[0].id:
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Specified replacement primary warehouse #{replacement_primary_hub_id} is not an active warehouse of this partner/platform.",
                        )
                    target_replacement_hub = other_active_hubs[0]
                else:
                    target_replacement_hub = other_active_hubs[0]
                    logger.info(
                        f"Single remaining warehouse #{target_replacement_hub.id} automatically promoted to primary upon deactivating warehouse #{warehouse.id}"
                    )
            else:
                # More than one other active warehouse exists: strictly require explicit selection
                if not replacement_primary_hub_id:
                    available_ids = [h.id for h in other_active_hubs]
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Multiple active warehouses exist {available_ids}. You must explicitly provide 'replacement_primary_hub_id' to designate the new primary warehouse before deactivating the current primary warehouse.",
                    )
                target_replacement_hub = next((h for h in other_active_hubs if h.id == replacement_primary_hub_id), None)
                if not target_replacement_hub:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Specified replacement primary warehouse #{replacement_primary_hub_id} is not an active warehouse of this partner/platform.",
                    )
                logger.info(
                    f"Warehouse #{target_replacement_hub.id} designated as primary via replacement upon deactivating warehouse #{warehouse.id}"
                )

        # 1. Demote old primary and mark inactive first, then flush to Postgres
        warehouse.is_primary = False
        warehouse.is_active = False
        warehouse.updated_by = current_user.id
        await db.flush()

        # 2. Promote target replacement hub if one exists
        if target_replacement_hub:
            target_replacement_hub.is_primary = True
            target_replacement_hub.updated_by = current_user.id
    else:
        warehouse.is_active = False
        warehouse.updated_by = current_user.id

    await db.commit()
    logger.info(f"Scope #{effective_partner_id if effective_partner_id is not None else 'Platform'} soft-deactivated warehouse #{warehouse.id}")

    return {
        "message": "Warehouse deactivated successfully.",
        "hub_id": warehouse.id,
        "is_active": False,
        "was_primary": was_primary,
    }
