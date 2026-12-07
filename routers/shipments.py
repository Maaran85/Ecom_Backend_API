from datetime import datetime
from typing import Optional, List, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.permissions import get_current_active_user
from models.cart import Order
from models.dealer import Dealer
from models.user import UserRole
from services.courier_adapter import CourierProviderRegistry
from services.shipment_service import ShipmentService

router = APIRouter(prefix="/shipments", tags=["Shipments & Tracking"])


class TrackingEventDTO(BaseModel):
    id: UUID
    status: str
    event_location: Optional[str] = None
    remarks: Optional[str] = None
    event_source: str
    event_timestamp: datetime

    class Config:
        from_attributes = True


class ShipmentResponse(BaseModel):
    id: UUID
    order_id: int
    order_item_id: Optional[int] = None
    seller_type: str
    partner_id: Optional[int] = None
    dealer_id: Optional[UUID] = None
    destination_hub_id: Optional[int] = None
    courier_provider: str
    delivery_method: str = "COURIER"
    courier_name: Optional[str] = None
    awb_number: Optional[str] = None
    tracking_url: Optional[str] = None
    shipment_status: str
    weight_kg: Optional[float] = None
    dimensions: Optional[str] = None
    package_notes: Optional[str] = None
    dispatched_at: Optional[datetime] = None
    dispatched_by: Optional[int] = None
    estimated_delivery: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    receipt_confirmed_at: Optional[datetime] = None
    received_qty: int = 0
    ordered_qty: int = 0
    rejected_qty: int = 0
    missing_qty: int = 0
    discrepancy_notes: Optional[str] = None
    exception_type: Optional[str] = None
    responsible_party: Optional[str] = None
    exception_reason: Optional[str] = None
    exception_evidence: Optional[str] = None
    exception_recorded_at: Optional[datetime] = None
    forfeiture_applied: bool = False
    tracking_events: List[TrackingEventDTO] = []

    class Config:
        from_attributes = True


class FulfillmentUpdateRequest(BaseModel):
    shipment_status: Optional[str] = None
    delivery_method: Optional[str] = None
    courier_provider: Optional[str] = None
    courier_name: Optional[str] = None
    awb_number: Optional[str] = None
    tracking_url: Optional[str] = None
    weight_kg: Optional[float] = None
    dimensions: Optional[str] = None
    package_notes: Optional[str] = None
    estimated_delivery: Optional[datetime] = None
    dispatched_at: Optional[datetime] = None
    event_location: Optional[str] = None
    remarks: Optional[str] = None


class ConfirmReceiptRequest(BaseModel):
    received_qty: Optional[int] = None
    notes: Optional[str] = None
    rejected_qty: Optional[int] = None
    missing_qty: Optional[int] = None
    discrepancy_notes: Optional[str] = None


class DeliveryExceptionRequest(BaseModel):
    exception_type: str
    responsible_party: str
    reason: str
    evidence: Optional[str] = None
    apply_forfeiture: bool = False


@router.get("/order/{order_id}", response_model=ShipmentResponse)
async def get_order_shipment(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    o_res = await db.execute(select(Order).where(Order.id == order_id))
    order = o_res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
    authorized = False
    if is_customer:
        authorized = (order.customer_id == current_user.id)
    elif current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        authorized = True
    elif order.partner_id and current_user.partner_id == order.partner_id:
        authorized = True
    else:
        d_res = await db.execute(select(Dealer).where(Dealer.user_id == current_user.id))
        dealer = d_res.scalar_one_or_none()
        if dealer and order.buyer_dealer_id == dealer.id:
            authorized = True
        else:
            shipment = await ShipmentService.get_shipment_for_order(db, order_id)
            if dealer and shipment and shipment.dealer_id == dealer.id:
                authorized = True

    if not authorized:
        raise HTTPException(status_code=403, detail="Not authorized to view this shipment")

    shipment = await ShipmentService.get_shipment_for_order(db, order_id)
    if not shipment:
        raise HTTPException(status_code=404, detail="Shipment not found for this order")
    return shipment


@router.put("/{shipment_id}/fulfillment", response_model=ShipmentResponse)
async def update_shipment_fulfillment(
    shipment_id: UUID,
    payload: FulfillmentUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    return await ShipmentService.update_fulfillment_and_dispatch(
        db=db,
        shipment_id=shipment_id,
        current_user=current_user,
        shipment_status=payload.shipment_status,
        delivery_method=payload.delivery_method,
        courier_provider=payload.courier_provider,
        courier_name=payload.courier_name,
        awb_number=payload.awb_number,
        tracking_url=payload.tracking_url,
        weight_kg=payload.weight_kg,
        dimensions=payload.dimensions,
        package_notes=payload.package_notes,
        estimated_delivery=payload.estimated_delivery,
        dispatched_at=payload.dispatched_at,
        event_location=payload.event_location,
        remarks=payload.remarks,
    )


@router.post("/webhook/{provider_code}")
async def courier_tracking_webhook(
    provider_code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    raw_body = await request.body()
    sig = request.headers.get("X-Courier-Signature")
    adapter = CourierProviderRegistry.get_adapter(provider_code)
    if sig is not None:
        valid = await adapter.verify_webhook(raw_body, sig)
        if not valid:
            raise HTTPException(status_code=401, detail="Invalid courier webhook signature")
    payload = await request.json()
    return await ShipmentService.process_tracking_webhook(db, provider_code, payload)


@router.post("/order/{order_id}/confirm-receipt", response_model=ShipmentResponse)
async def confirm_type_a_order_receipt(
    order_id: int,
    payload: Optional[ConfirmReceiptRequest] = None,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    return await ShipmentService.confirm_type_a_receipt(
        db=db,
        order_id=order_id,
        current_user=current_user,
        received_qty=payload.received_qty if payload else None,
        notes=payload.notes if payload else None,
        rejected_qty=payload.rejected_qty if payload else None,
        missing_qty=payload.missing_qty if payload else None,
        discrepancy_notes=payload.discrepancy_notes if payload else None,
    )


@router.post("/{shipment_id}/delivery-exception", response_model=ShipmentResponse)
async def record_shipment_delivery_exception(
    shipment_id: UUID,
    payload: DeliveryExceptionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    return await ShipmentService.record_delivery_exception(
        db=db,
        shipment_id=shipment_id,
        current_user=current_user,
        exception_type=payload.exception_type,
        responsible_party=payload.responsible_party,
        reason=payload.reason,
        evidence=payload.evidence,
        apply_forfeiture=payload.apply_forfeiture,
    )


@router.post("/order/{order_id}/confirm-delivery", response_model=ShipmentResponse)
async def confirm_type_b_order_delivery(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    return await ShipmentService.confirm_type_b_delivery(
        db=db,
        order_id=order_id,
        current_user=current_user,
    )
