"""
Partner Admin Campaign Management (Flash Sales) router.
"""
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from datetime import datetime, timezone
from typing import Optional
from core.database import get_db
from core.permissions import PARTNER_ROLES, get_current_active_user
from models import FlashSale, CampaignParticipation, Product, Dealer, User
from models.user import UserRole


async def require_campaign_admin(
    current_user: User = Depends(get_current_active_user),
) -> User:
    """Require Partner Admin/Staff or Platform Admin; explicitly reject Dealer/Customer roles."""
    allowed_roles = PARTNER_ROLES + [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.ADMIN_USER]
    if getattr(current_user, "role", None) not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Partner Admin or Admin access required",
        )
    return current_user
from schemas.flash_sale import (
    FlashSaleCreate,
    FlashSaleUpdate,
    FlashSale as FlashSaleSchema,
    FlashSaleDetail,
    FlashSaleWithProducts,
    CampaignParticipantSummary,
    compute_campaign_status,
)
from services.tax_service import TaxService

router = APIRouter()


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _assert_partner_campaign_access(sale: FlashSale, current_user: User) -> None:
    """Ensure a partner-scoped admin cannot access or mutate another partner's campaign."""
    user_partner_id = getattr(current_user, "partner_id", None)
    is_platform_super = getattr(current_user, "role", None) in (UserRole.SUPER_ADMIN, UserRole.ADMIN) and user_partner_id is None
    if is_platform_super:
        return
    if user_partner_id is not None and sale.partner_id != user_partner_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access another partner's campaign",
        )


def _serialize_campaign(sale: FlashSale, participants_count: int = 0) -> dict:
    return {
        "id": sale.id,
        "name": sale.name,
        "description": sale.description,
        "discount_percentage": sale.discount_percentage,
        "start_time": sale.start_time,
        "end_time": sale.end_time,
        "status": compute_campaign_status(sale),
        "is_active": sale.is_active,
        "partner_id": sale.partner_id,
        "created_by_user_id": sale.created_by_user_id,
        "participants_count": participants_count,
        "product_ids": sale.product_ids,
        "category_ids": sale.category_ids,
        "dealer_id": sale.dealer_id,
        "created_at": sale.created_at,
        "updated_at": sale.updated_at,
    }


@router.post("", response_model=FlashSaleSchema, status_code=status.HTTP_201_CREATED)
async def create_flash_sale(
    sale_data: FlashSaleCreate,
    current_user: User = Depends(require_campaign_admin),
    db: AsyncSession = Depends(get_db),
):
    """Create a centralized discount campaign (Partner Admin / Admin only)."""
    start_utc = _ensure_utc(sale_data.start_time)
    end_utc = _ensure_utc(sale_data.end_time)

    if end_utc < start_utc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="End date must be on or after start date",
        )

    # Prevent duplicate submission with identical name and dates within the same partner
    user_partner_id = getattr(current_user, "partner_id", None)
    dup_conditions = [
        func.lower(FlashSale.name) == sale_data.name.lower(),
        FlashSale.start_time == start_utc,
        FlashSale.end_time == end_utc,
        FlashSale.status != "CANCELLED",
    ]
    if user_partner_id is not None:
        dup_conditions.append(FlashSale.partner_id == user_partner_id)
    else:
        dup_conditions.append(FlashSale.partner_id.is_(None))
    dup_res = await db.execute(select(FlashSale).where(*dup_conditions))
    if dup_res.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A campaign with the same name and duration already exists",
        )

    initial_status = "DRAFT" if sale_data.is_draft else "SCHEDULED"
    flash_sale = FlashSale(
        name=sale_data.name,
        description=sale_data.description,
        discount_percentage=None,
        start_time=start_utc,
        end_time=end_utc,
        status=initial_status,
        is_active=True if not sale_data.is_draft else sale_data.is_active,
        created_by_user_id=current_user.id,
        partner_id=getattr(current_user, "partner_id", None),
    )

    db.add(flash_sale)
    await db.commit()
    await db.refresh(flash_sale)

    return _serialize_campaign(flash_sale, participants_count=0)


@router.get("", response_model=list[FlashSaleSchema])
async def list_flash_sales(
    skip: int = 0,
    limit: int = 100,
    status_filter: Optional[str] = Query(None, alias="status"),
    current_user: User = Depends(require_campaign_admin),
    db: AsyncSession = Depends(get_db),
):
    """List all campaigns with live derived lifecycle status and participant counts."""
    query = select(FlashSale).order_by(FlashSale.created_at.desc())
    user_partner_id = getattr(current_user, "partner_id", None)
    is_platform_super = getattr(current_user, "role", None) in (UserRole.SUPER_ADMIN, UserRole.ADMIN) and user_partner_id is None
    if not is_platform_super and user_partner_id is not None:
        query = query.where(FlashSale.partner_id == user_partner_id)
    query = query.offset(skip).limit(limit)
    result = await db.execute(query)
    sales = result.scalars().all()

    sale_ids = [s.id for s in sales]
    counts_map: dict[int, int] = {}
    if sale_ids:
        cnt_res = await db.execute(
            select(CampaignParticipation.campaign_id, func.count(CampaignParticipation.id))
            .where(
                CampaignParticipation.campaign_id.in_(sale_ids),
                CampaignParticipation.status == "ACTIVE",
            )
            .group_by(CampaignParticipation.campaign_id)
        )
        for cid, cnt in cnt_res.all():
            counts_map[cid] = int(cnt)

    serialized = [_serialize_campaign(s, counts_map.get(s.id, 0)) for s in sales]
    if status_filter and status_filter.upper() != "ALL":
        target = status_filter.upper()
        serialized = [s for s in serialized if s["status"] == target]

    return serialized


@router.get("/active", response_model=list[FlashSaleWithProducts])
async def get_active_flash_sales(
    db: AsyncSession = Depends(get_db),
):
    """Get currently active campaigns with participating dealers' discounted products."""
    now = datetime.now(timezone.utc)

    result = await db.execute(
        select(FlashSale)
        .options(selectinload(FlashSale.participations))
        .where(
            FlashSale.is_active == True,
            FlashSale.status.notin_(["DRAFT", "CANCELLED"]),
            FlashSale.start_time <= now,
            FlashSale.end_time >= now,
        )
    )
    sales = result.scalars().all()

    enriched_sales = []
    for sale in sales:
        active_parts = [p for p in (sale.participations or []) if p.status == "ACTIVE"]
        all_product_ids = []
        part_by_pid: dict[str, float] = {}
        for part in active_parts:
            for pid in (part.product_ids or []):
                all_product_ids.append(pid)
                part_by_pid[str(pid)] = float(part.discount_percentage)

        # Fallback for any legacy flash_sale without participations
        if not all_product_ids and sale.product_ids and sale.discount_percentage:
            all_product_ids = list(sale.product_ids)
            for pid in all_product_ids:
                part_by_pid[str(pid)] = float(sale.discount_percentage)

        products_data = []
        if all_product_ids:
            products_result = await db.execute(
                select(Product).where(Product.id.in_(all_product_ids), Product.is_deleted == False)
            )
            db_products = products_result.scalars().all()
            if db_products:
                await TaxService.apply_dynamic_product_pricing(db, db_products)
            for p in db_products:
                disc_pct = float(p.discount_percentage) if p.discount_percentage is not None else part_by_pid.get(str(p.id), 0.0)
                base_mrp = float(p.mrp or p.selling_price or p.dealer_price or 0.0)
                products_data.append({
                    "id": p.id,
                    "name": p.name,
                    "price": base_mrp,
                    "mrp": p.mrp,
                    "selling_price": p.selling_price,
                    "discount_price": p.discount_price,
                    "images": p.images if p.images else [],
                    "discount_percentage": int(round(disc_pct)) if disc_pct else None,
                    "flash_sale_price": p.selling_price,
                    "stock": p.stock if getattr(p, "stock", None) is not None else 1,
                    "dealer_id": p.dealer_id,
                    "average_rating": p.average_rating,
                    "campaign_name": sale.name,
                })

        sale_dict = _serialize_campaign(sale, participants_count=len(active_parts))
        if sale_dict.get("discount_percentage") is None and active_parts:
            max_pct = max((float(p.discount_percentage) for p in active_parts if p.discount_percentage), default=None)
            sale_dict["discount_percentage"] = max_pct
        sale_dict["products"] = products_data
        enriched_sales.append(sale_dict)

    return enriched_sales


@router.get("/{sale_id}", response_model=FlashSaleDetail)
async def get_flash_sale(
    sale_id: int,
    current_user: User = Depends(require_campaign_admin),
    db: AsyncSession = Depends(get_db),
):
    """Get campaign details and participating dealers (Partner Admin / Admin only)."""
    result = await db.execute(
        select(FlashSale)
        .options(selectinload(FlashSale.participations).selectinload(CampaignParticipation.dealer))
        .where(FlashSale.id == sale_id)
    )
    sale = result.scalar_one_or_none()

    if not sale:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    _assert_partner_campaign_access(sale, current_user)

    participants = []
    active_count = 0
    for part in (sale.participations or []):
        if part.status == "ACTIVE":
            active_count += 1
        pids = part.product_ids or []
        participants.append(
            CampaignParticipantSummary(
                id=part.id,
                campaign_id=part.campaign_id,
                dealer_id=part.dealer_id,
                dealer_name=part.dealer.business_name if part.dealer else None,
                discount_percentage=part.discount_percentage,
                product_ids=pids,
                products_count=len(pids),
                status=part.status,
                joined_at=part.joined_at,
                updated_at=part.updated_at,
            )
        )

    data = _serialize_campaign(sale, participants_count=active_count)
    data["participants"] = participants
    return data


@router.put("/{sale_id}", response_model=FlashSaleSchema)
async def update_flash_sale(
    sale_id: int,
    sale_data: FlashSaleUpdate,
    current_user: User = Depends(require_campaign_admin),
    db: AsyncSession = Depends(get_db),
):
    """Update campaign name/duration (Partner Admin / Admin only). Preserves dealer participations."""
    result = await db.execute(select(FlashSale).where(FlashSale.id == sale_id))
    sale = result.scalar_one_or_none()

    if not sale:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    _assert_partner_campaign_access(sale, current_user)

    current_status = compute_campaign_status(sale)
    if current_status in ("CANCELLED", "EXPIRED"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot edit a {current_status.lower()} campaign",
        )

    updates = sale_data.model_dump(exclude_unset=True)
    new_start = _ensure_utc(updates["start_time"]) if "start_time" in updates and updates["start_time"] is not None else _ensure_utc(sale.start_time)
    new_end = _ensure_utc(updates["end_time"]) if "end_time" in updates and updates["end_time"] is not None else _ensure_utc(sale.end_time)

    if new_end < new_start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="End date must be on or after start date",
        )

    if "name" in updates and updates["name"] is not None:
        sale.name = updates["name"]
    if "description" in updates:
        sale.description = updates["description"]
    if "start_time" in updates and updates["start_time"] is not None:
        sale.start_time = new_start
    if "end_time" in updates and updates["end_time"] is not None:
        sale.end_time = new_end
    if "is_draft" in updates and updates["is_draft"] is not None:
        sale.status = "DRAFT" if updates["is_draft"] else "SCHEDULED"
        if not updates["is_draft"]:
            sale.is_active = True
    if "is_active" in updates and updates["is_active"] is not None:
        sale.is_active = updates["is_active"]
        if not sale.is_active:
            sale.status = "CANCELLED"

    await db.commit()
    await db.refresh(sale)

    cnt_res = await db.execute(
        select(func.count(CampaignParticipation.id)).where(
            CampaignParticipation.campaign_id == sale.id,
            CampaignParticipation.status == "ACTIVE",
        )
    )
    active_cnt = int(cnt_res.scalar() or 0)
    return _serialize_campaign(sale, participants_count=active_cnt)


@router.post("/{sale_id}/cancel", response_model=FlashSaleSchema)
async def cancel_flash_sale(
    sale_id: int,
    current_user: User = Depends(require_campaign_admin),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a campaign, preserving historical participation records and notifying dealers."""
    result = await db.execute(
        select(FlashSale)
        .options(selectinload(FlashSale.participations).selectinload(CampaignParticipation.dealer))
        .where(FlashSale.id == sale_id)
    )
    sale = result.scalar_one_or_none()

    if not sale:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    _assert_partner_campaign_access(sale, current_user)

    current_status = compute_campaign_status(sale)
    if current_status == "CANCELLED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Campaign is already cancelled")
    if current_status == "EXPIRED":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot cancel an expired campaign")

    sale.status = "CANCELLED"
    sale.is_active = False

    # Notify participating dealers if possible
    try:
        from models.notification import Notification, NotificationType, NotificationChannel
        for part in (sale.participations or []):
            if part.status == "ACTIVE" and part.dealer and part.dealer.user_id:
                notif = Notification(
                    user_id=part.dealer.user_id,
                    title="Campaign Cancelled",
                    message=f"The discount campaign '{sale.name}' has been cancelled by Partner Admin.",
                    type=NotificationType.PROMOTIONAL,
                    channel=NotificationChannel.IN_APP,
                    is_sent=True,
                )
                db.add(notif)
    except Exception:
        pass

    await db.commit()
    await db.refresh(sale)

    active_cnt = sum(1 for p in (sale.participations or []) if p.status == "ACTIVE")
    return _serialize_campaign(sale, participants_count=active_cnt)


@router.delete("/{sale_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_flash_sale(
    sale_id: int,
    current_user: User = Depends(require_campaign_admin),
    db: AsyncSession = Depends(get_db),
):
    """Delete a draft or unjoined campaign (Partner Admin / Admin only)."""
    result = await db.execute(select(FlashSale).where(FlashSale.id == sale_id))
    sale = result.scalar_one_or_none()

    if not sale:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Campaign not found")
    _assert_partner_campaign_access(sale, current_user)

    cnt_res = await db.execute(
        select(func.count(CampaignParticipation.id)).where(CampaignParticipation.campaign_id == sale.id)
    )
    if int(cnt_res.scalar() or 0) > 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete a campaign with dealer participations. Cancel it instead.",
        )

    await db.delete(sale)
    await db.commit()
    return None
