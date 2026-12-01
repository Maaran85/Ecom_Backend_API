from datetime import datetime
from typing import Optional, List
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from core.database import get_db
from core.permissions import get_current_active_user
from models.partner_settlement import PartnerSettlement
from models.user import User, UserRole
from services.partner_settlement_service import PartnerSettlementService

router = APIRouter(prefix="/partner-settlements", tags=["Partner Settlements"])


class MarkSettlementPaidRequest(BaseModel):
    payment_reference: str
    payment_notes: Optional[str] = None


class HoldSettlementRequest(BaseModel):
    hold: bool
    reason: Optional[str] = None


def _serialize_settlement(ps: PartnerSettlement) -> dict:
    return {
        "id": str(ps.id),
        "settlement_number": ps.settlement_number,
        "order_id": ps.order_id,
        "order_number": ps.order.order_number if ps.order else None,
        "auction_id": str(ps.auction_id) if ps.auction_id else None,
        "partner_id": ps.partner_id,
        "partner_name": ps.partner.partner_name if ps.partner else None,
        "dealer_id": str(ps.dealer_id),
        "dealer_name": ps.dealer.business_name if ps.dealer else None,
        "shipment_id": str(ps.shipment_id) if ps.shipment_id else None,
        "ordered_qty": ps.ordered_qty,
        "accepted_qty": ps.accepted_qty,
        "gross_order_amount": ps.gross_order_amount,
        "platform_commission": ps.platform_commission,
        "platform_fees": ps.platform_fees,
        "fee_gst": ps.fee_gst,
        "total_deductions": ps.total_deductions,
        "net_settlement_amount": ps.net_settlement_amount,
        "eligibility_status": ps.eligibility_status,
        "receipt_confirmed_at": ps.receipt_confirmed_at,
        "payment_reference": ps.payment_reference,
        "payment_notes": ps.payment_notes,
        "paid_at": ps.paid_at,
        "created_at": ps.created_at,
        "updated_at": ps.updated_at,
    }


@router.get("")
async def list_partner_settlements(
    status_filter: Optional[str] = Query(None, alias="status"),
    partner_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]
    is_partner = current_user.partner_id is not None or str(current_user.role.value).startswith("partner")
    if not is_admin and not is_partner:
        raise HTTPException(status_code=403, detail="Not authorized to view partner settlements")

    q = (
        select(PartnerSettlement)
        .options(
            joinedload(PartnerSettlement.order),
            joinedload(PartnerSettlement.partner),
            joinedload(PartnerSettlement.dealer),
        )
        .order_by(PartnerSettlement.created_at.desc())
    )
    if not is_admin and current_user.partner_id:
        q = q.where(PartnerSettlement.partner_id == current_user.partner_id)
    elif partner_id:
        q = q.where(PartnerSettlement.partner_id == partner_id)

    if status_filter:
        q = q.where(PartnerSettlement.eligibility_status == status_filter.upper())

    rows = (await db.execute(q)).scalars().all()
    return [_serialize_settlement(r) for r in rows]


@router.get("/{settlement_id}")
async def get_partner_settlement(
    settlement_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    res = await db.execute(
        select(PartnerSettlement)
        .options(
            joinedload(PartnerSettlement.order),
            joinedload(PartnerSettlement.partner),
            joinedload(PartnerSettlement.dealer),
        )
        .where(PartnerSettlement.id == settlement_id)
    )
    ps = res.scalar_one_or_none()
    if not ps:
        raise HTTPException(status_code=404, detail="Partner settlement not found")

    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]
    if not is_admin and current_user.partner_id != ps.partner_id:
        raise HTTPException(status_code=403, detail="Not authorized to view this partner settlement")
    return _serialize_settlement(ps)


@router.post("/{settlement_id}/mark-paid")
async def mark_partner_settlement_paid(
    settlement_id: UUID,
    payload: MarkSettlementPaidRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    ps = await PartnerSettlementService.mark_settlement_paid(
        db=db,
        settlement_id=settlement_id,
        current_user=current_user,
        payment_reference=payload.payment_reference,
        payment_notes=payload.payment_notes,
    )
    res = await db.execute(
        select(PartnerSettlement)
        .options(
            joinedload(PartnerSettlement.order),
            joinedload(PartnerSettlement.partner),
            joinedload(PartnerSettlement.dealer),
        )
        .where(PartnerSettlement.id == ps.id)
    )
    return _serialize_settlement(res.scalar_one())


@router.post("/{settlement_id}/hold")
async def hold_partner_settlement(
    settlement_id: UUID,
    payload: HoldSettlementRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    ps = await PartnerSettlementService.set_settlement_hold(
        db=db,
        settlement_id=settlement_id,
        current_user=current_user,
        hold=payload.hold,
        reason=payload.reason,
    )
    res = await db.execute(
        select(PartnerSettlement)
        .options(
            joinedload(PartnerSettlement.order),
            joinedload(PartnerSettlement.partner),
            joinedload(PartnerSettlement.dealer),
        )
        .where(PartnerSettlement.id == ps.id)
    )
    return _serialize_settlement(res.scalar_one())
