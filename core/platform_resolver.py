import logging
from typing import Optional, List
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.exc import IntegrityError
from models.partner import Partner
from models.hub import DeliveryHub

logger = logging.getLogger("mulikart.platform")

CANONICAL_MULIKART_LICENSE_KEY = "MULIKART_PLATFORM"
CANONICAL_MULIKART_PARTNER_NAME = "MuliKart Platform"
CANONICAL_CENTRAL_WAREHOUSE_NAME = "MuliKart Central Auction Warehouse"

async def get_or_create_canonical_mulikart_partner(db: AsyncSession) -> Partner:
    """
    Idempotently resolves or creates the single canonical MuliKart Platform Partner entity.
    Guaranteed unique via unique index on license_key ('MULIKART_PLATFORM').
    Handles concurrency safely using nested transactions (SAVEPOINT) to prevent session corruption.
    """
    res = await db.execute(
        select(Partner).where(Partner.license_key == CANONICAL_MULIKART_LICENSE_KEY)
    )
    partner = res.scalar_one_or_none()
    if partner:
        return partner

    # Check by partner_name as secondary match
    res_name = await db.execute(
        select(Partner).where(Partner.partner_name == CANONICAL_MULIKART_PARTNER_NAME)
    )
    partner = res_name.scalar_one_or_none()
    if partner:
        if not partner.license_key:
            try:
                async with db.begin_nested():
                    partner.license_key = CANONICAL_MULIKART_LICENSE_KEY
                    await db.flush()
                await db.commit()
                await db.refresh(partner)
            except IntegrityError:
                res_retry = await db.execute(
                    select(Partner).where(Partner.license_key == CANONICAL_MULIKART_LICENSE_KEY)
                )
                return res_retry.scalar_one()
        return partner

    # Create canonical MuliKart Partner safely with nested transaction to catch concurrent insert races
    partner = Partner(
        partner_name=CANONICAL_MULIKART_PARTNER_NAME,
        license_key=CANONICAL_MULIKART_LICENSE_KEY,
        support_email="support@mulikart.com",
        support_phone="1800-MULIKART",
        address="MuliKart Headquarters, Corporate Logistics Center",
        city="Bengaluru",
        state="Karnataka",
        pincode="560001",
        plan_type="Enterprise",
        is_active=True,
    )
    try:
        async with db.begin_nested():
            db.add(partner)
            await db.flush()
        await db.commit()
        await db.refresh(partner)
        logger.info(f"Initialized canonical MuliKart Platform Partner entity #{partner.id}")
        return partner
    except IntegrityError:
        # A concurrent worker committed the canonical partner first
        res_existing = await db.execute(
            select(Partner).where(Partner.license_key == CANONICAL_MULIKART_LICENSE_KEY)
        )
        existing = res_existing.scalar_one_or_none()
        if existing:
            return existing
        raise


async def resolve_admin_partner_id(db: AsyncSession, user) -> int:
    """
    Resolves the Partner ID for an Admin (Partner) user or Partner staff user.
    - If user.partner_id is already set, returns it.
    - If user is ADMIN / ADMIN_USER without a partner_id, idempotently maps/provisions
      the canonical MuliKart Platform Partner and persists user.partner_id.
    - Never creates a separate Partner login or maps SUPER_ADMIN.
    """
    if getattr(user, "partner_id", None):
        return user.partner_id
    partner = await get_or_create_canonical_mulikart_partner(db)
    user.partner_id = partner.id
    await db.flush()
    await db.commit()
    await db.refresh(user)
    return partner.id


async def get_or_create_canonical_central_warehouse(db: AsyncSession) -> DeliveryHub:
    """
    Resolves the single canonical MuliKart Central Auction Warehouse.
    Structure: partner_id IS NULL, dealer_id IS NULL, is_showroom = False, is_active = True, is_primary = True.
    
    Safety Rules:
    - Never silently selects or promotes an arbitrary lowest-ID or legacy test warehouse.
    - If multiple active primary platform warehouses exist, raises a clear error.
    - If no primary warehouse exists, checks for a named canonical warehouse or raises a clear configuration error.
    """
    # 1. Query for designated active primary platform warehouses
    res = await db.execute(
        select(DeliveryHub).where(
            DeliveryHub.partner_id.is_(None),
            DeliveryHub.dealer_id.is_(None),
            DeliveryHub.is_active == True,
            DeliveryHub.is_primary == True,
            DeliveryHub.is_showroom == False,
        )
    )
    primary_hubs: List[DeliveryHub] = res.scalars().all()

    if len(primary_hubs) == 1:
        hub = primary_hubs[0]
        return hub
    elif len(primary_hubs) > 1:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Ambiguous platform warehouse configuration: found {len(primary_hubs)} active primary platform warehouses. Exactly one primary central warehouse must be designated."
        )

    # 2. Check if an active platform warehouse named 'MuliKart Central Auction Warehouse' exists
    res_named = await db.execute(
        select(DeliveryHub).where(
            DeliveryHub.name == CANONICAL_CENTRAL_WAREHOUSE_NAME,
            DeliveryHub.partner_id.is_(None),
            DeliveryHub.dealer_id.is_(None),
            DeliveryHub.is_active == True,
            DeliveryHub.is_showroom == False,
        )
    )
    named_hubs: List[DeliveryHub] = res_named.scalars().all()
    if len(named_hubs) == 1:
        hub = named_hubs[0]
        hub.is_primary = True
        await db.commit()
        await db.refresh(hub)
        return hub
    elif len(named_hubs) > 1:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Ambiguous platform warehouse configuration: found {len(named_hubs)} active warehouses named '{CANONICAL_CENTRAL_WAREHOUSE_NAME}'."
        )

    # 3. No arbitrary promotion of legacy warehouses — raise a clear configuration error
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Canonical Central Auction Warehouse is not configured or cannot be identified unambiguously. Please ensure exactly one active primary platform warehouse is designated."
    )
