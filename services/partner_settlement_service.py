"""
Post-Receipt Type A Partner Settlement Service.
Business Rule: Partner settlement remains PENDING_RECEIPT until the winning dealer
confirms goods receipt at their registered delivery hub.
"""
import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, List, Any
from uuid import UUID
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, joinedload

from models.cart import Order, OrderItem, OrderStatus
from models.partner_settlement import PartnerSettlement, PartnerSettlementStatus
from models.shipment import Shipment
from models.user import UserRole
from services.fee_service import compute_item_fees

logger = logging.getLogger(__name__)


def _r2(val: float) -> float:
    return float(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class PartnerSettlementService:
    @classmethod
    async def create_pending_settlement(
        cls,
        db: AsyncSession,
        order: Order,
        order_item: OrderItem,
        shipment: Optional[Shipment] = None,
    ) -> Optional[PartnerSettlement]:
        """Idempotently creates a PartnerSettlement in PENDING_RECEIPT state for Type A orders."""
        if not order.partner_id or not order.buyer_dealer_id:
            return None

        existing_res = await db.execute(
            select(PartnerSettlement).where(PartnerSettlement.order_id == order.id)
        )
        existing = existing_res.scalar_one_or_none()
        if existing:
            return existing

        stl_num = f"PSTL-{datetime.now(timezone.utc).year}-{order.id:06d}-{uuid.uuid4().hex[:4].upper()}"
        ps = PartnerSettlement(
            settlement_number=stl_num,
            order_id=order.id,
            auction_id=order.auction_id,
            partner_id=order.partner_id,
            dealer_id=order.buyer_dealer_id,
            shipment_id=shipment.id if shipment else None,
            ordered_qty=order_item.quantity,
            accepted_qty=0,
            gross_order_amount=float(order.subtotal or 0.0),
            platform_commission=0.0,
            platform_fees=0.0,
            fee_gst=0.0,
            total_deductions=0.0,
            net_settlement_amount=0.0,
            eligibility_status=PartnerSettlementStatus.PENDING_RECEIPT.value,
        )
        db.add(ps)
        await db.flush()
        return ps

    @classmethod
    async def mark_eligible_on_receipt(
        cls,
        db: AsyncSession,
        order: Order,
        shipment: Shipment,
        accepted_qty: int,
        current_user: Any,
    ) -> Optional[PartnerSettlement]:
        """
        Transitions Type A PartnerSettlement from PENDING_RECEIPT -> ELIGIBLE
        ONLY after dealer confirms goods receipt. Calculates commission & fees on accepted_qty.
        """
        if not order.partner_id or not order.buyer_dealer_id:
            return None
        if order.status == OrderStatus.CANCELLED:
            raise HTTPException(status_code=400, detail="Cannot settle a cancelled order")
        if shipment.receipt_confirmed_at is None:
            raise HTTPException(status_code=400, detail="Dealer receipt must be confirmed before settlement eligibility")

        res = await db.execute(
            select(PartnerSettlement)
            .where(PartnerSettlement.order_id == order.id)
            .with_for_update(of=PartnerSettlement)
        )
        ps = res.scalar_one_or_none()
        order_item = order.items[0] if order.items else None
        if not ps:
            if not order_item:
                return None
            ps = await cls.create_pending_settlement(db, order, order_item, shipment)

        # Idempotent guard: already eligible, processing, or settled
        if ps.eligibility_status in (
            PartnerSettlementStatus.ELIGIBLE.value,
            PartnerSettlementStatus.PROCESSING.value,
            PartnerSettlementStatus.SETTLED.value,
        ):
            return ps

        if ps.eligibility_status == PartnerSettlementStatus.CANCELLED.value:
            raise HTTPException(status_code=400, detail="Settlement was cancelled")

        unit_price = float(order_item.price) if order_item else 0.0
        gross_accepted = _r2(unit_price * accepted_qty)

        # Reuse platform FeeService; fall back safely if fee config is unseeded
        platform_commission = 0.0
        platform_fees = 0.0
        fee_gst = 0.0
        snapshot = {
            "ordered_qty": ps.ordered_qty,
            "accepted_qty": accepted_qty,
            "partial_receipt": accepted_qty < ps.ordered_qty,
            "unit_price": unit_price,
            "gross_accepted": gross_accepted,
        }
        try:
            if order_item:
                fees = await compute_item_fees(db, order_item, order, gross_accepted)
                platform_commission = _r2(fees.get("marketing_fee_amount", 0.0))
                platform_fees = _r2(fees.get("marketplace_dealer_fee", 0.0))
                fee_gst = _r2(
                    fees.get("marketplace_fee_gst_amount", 0.0)
                    + fees.get("marketing_fee_gst_amount", 0.0)
                )
                snapshot["fee_source"] = "FeeService"
        except Exception as fe:
            logger.warning(f"FeeService fallback for PartnerSettlement order #{order.id}: {fe}")
            platform_commission = _r2(gross_accepted * 0.02)
            platform_fees = _r2(gross_accepted * 0.01)
            fee_gst = _r2((platform_commission + platform_fees) * 0.18)
            snapshot["fee_source"] = "FallbackDefault(2%+1%+18%GST)"

        total_deductions = _r2(platform_commission + platform_fees + fee_gst)
        net_amount = _r2(max(0.0, gross_accepted - total_deductions))

        ps.shipment_id = shipment.id
        ps.accepted_qty = accepted_qty
        ps.gross_order_amount = gross_accepted
        ps.platform_commission = platform_commission
        ps.platform_fees = platform_fees
        ps.fee_gst = fee_gst
        ps.total_deductions = total_deductions
        ps.net_settlement_amount = net_amount
        ps.eligibility_status = PartnerSettlementStatus.ELIGIBLE.value
        ps.receipt_confirmed_at = shipment.receipt_confirmed_at
        ps.receipt_confirmed_by = getattr(current_user, "id", None)
        ps.calculation_snapshot = snapshot

        await db.flush()
        return ps

    @classmethod
    async def mark_settlement_paid(
        cls,
        db: AsyncSession,
        settlement_id: UUID,
        current_user: Any,
        payment_reference: str,
        payment_notes: Optional[str] = None,
    ) -> PartnerSettlement:
        if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can record partner settlement payments")

        res = await db.execute(
            select(PartnerSettlement)
            .options(joinedload(PartnerSettlement.partner), joinedload(PartnerSettlement.dealer), joinedload(PartnerSettlement.order))
            .where(PartnerSettlement.id == settlement_id)
            .with_for_update(of=PartnerSettlement)
        )
        ps = res.scalar_one_or_none()
        if not ps:
            raise HTTPException(status_code=404, detail="Partner settlement record not found")

        if ps.eligibility_status == PartnerSettlementStatus.SETTLED.value:
            return ps
        if ps.eligibility_status == PartnerSettlementStatus.PENDING_RECEIPT.value:
            raise HTTPException(
                status_code=400,
                detail="Settlement is PENDING_RECEIPT. Dealer must confirm goods receipt before payout.",
            )
        if ps.eligibility_status not in (
            PartnerSettlementStatus.ELIGIBLE.value,
            PartnerSettlementStatus.PROCESSING.value,
        ):
            raise HTTPException(
                status_code=400,
                detail=f"Cannot pay settlement in '{ps.eligibility_status}' status",
            )
        if not payment_reference or not payment_reference.strip():
            raise HTTPException(status_code=400, detail="Payment reference is required")

        ps.eligibility_status = PartnerSettlementStatus.SETTLED.value
        ps.payment_reference = payment_reference.strip()
        ps.payment_notes = payment_notes.strip() if payment_notes else None
        ps.paid_at = datetime.now(timezone.utc)
        ps.paid_by = current_user.id
        await db.commit()
        await db.refresh(ps)
        return ps

    @classmethod
    async def set_settlement_hold(
        cls,
        db: AsyncSession,
        settlement_id: UUID,
        current_user: Any,
        hold: bool,
        reason: Optional[str] = None,
    ) -> PartnerSettlement:
        if current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can hold or release partner settlements")

        res = await db.execute(select(PartnerSettlement).where(PartnerSettlement.id == settlement_id).with_for_update(of=PartnerSettlement))
        ps = res.scalar_one_or_none()
        if not ps:
            raise HTTPException(status_code=404, detail="Partner settlement record not found")
        if ps.eligibility_status in (PartnerSettlementStatus.SETTLED.value, PartnerSettlementStatus.PENDING_RECEIPT.value):
            raise HTTPException(status_code=400, detail=f"Cannot change hold state from {ps.eligibility_status}")

        ps.eligibility_status = PartnerSettlementStatus.ON_HOLD.value if hold else PartnerSettlementStatus.ELIGIBLE.value
        if reason:
            ps.payment_notes = reason.strip()
        await db.commit()
        await db.refresh(ps)
        return ps

    @classmethod
    async def cancel_settlement_for_order(cls, db: AsyncSession, order_id: int) -> None:
        res = await db.execute(select(PartnerSettlement).where(PartnerSettlement.order_id == order_id))
        ps = res.scalar_one_or_none()
        if ps and ps.eligibility_status == PartnerSettlementStatus.PENDING_RECEIPT.value:
            ps.eligibility_status = PartnerSettlementStatus.CANCELLED.value
            await db.flush()
