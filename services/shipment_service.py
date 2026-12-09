"""
Unified Shipment, Courier Tracking & Receipt Confirmation Service.
Reuses Order and OrderItem while preserving full ShipmentTrackingEvent history.
"""
import logging
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from models.cart import Order, OrderItem, OrderStatus
from models.dealer import Dealer
from models.hub import DeliveryHub
from models.inventory import ProductInventory, StockMovement, MovementType
from models.shipment import Shipment, ShipmentTrackingEvent, ShipmentStatus
from models.user import User, UserRole
from services.courier_adapter import CourierProviderRegistry

logger = logging.getLogger(__name__)

# Mapping from ShipmentStatus -> OrderStatus & OrderItem.status
SHIPMENT_TO_ORDER_STATUS: Dict[str, tuple] = {
    ShipmentStatus.PENDING_FULFILLMENT.value: (OrderStatus.CONFIRMED, "confirmed"),
    ShipmentStatus.PROCESSING.value: (OrderStatus.PROCESSING, "processing"),
    ShipmentStatus.PACKED.value: (OrderStatus.PACKED, "packed"),
    ShipmentStatus.READY_FOR_DISPATCH.value: (OrderStatus.READY_FOR_DISPATCH, "ready_for_dispatch"),
    ShipmentStatus.SHIPMENT_CREATED.value: (OrderStatus.READY_FOR_DISPATCH, "ready_for_dispatch"),
    ShipmentStatus.PICKUP_SCHEDULED.value: (OrderStatus.READY_FOR_DISPATCH, "ready_for_dispatch"),
    ShipmentStatus.PICKED_UP.value: (OrderStatus.DISPATCHED, "dispatched"),
    ShipmentStatus.IN_TRANSIT.value: (OrderStatus.IN_TRANSIT, "shipped"),
    ShipmentStatus.OUT_FOR_DELIVERY.value: (OrderStatus.OUT_FOR_DELIVERY, "out_for_delivery"),
    ShipmentStatus.DELIVERED.value: (OrderStatus.DELIVERED, "delivered"),
    ShipmentStatus.DELIVERY_FAILED.value: (OrderStatus.UNDELIVERED, "undelivered"),
    ShipmentStatus.RETURN_TO_ORIGIN.value: (OrderStatus.RETURNED, "returning"),
    ShipmentStatus.RETURNED.value: (OrderStatus.RETURNED, "returned"),
    ShipmentStatus.CANCELLED.value: (OrderStatus.CANCELLED, "cancelled"),
}

# Strict forward-only progression rank for normal fulfillment -> delivery flow
SHIPMENT_STATUS_RANK: Dict[str, int] = {
    ShipmentStatus.PENDING_FULFILLMENT.value: 0,
    ShipmentStatus.PROCESSING.value: 1,
    ShipmentStatus.PACKED.value: 2,
    ShipmentStatus.READY_FOR_DISPATCH.value: 3,
    ShipmentStatus.SHIPMENT_CREATED.value: 3,
    ShipmentStatus.PICKUP_SCHEDULED.value: 3,
    ShipmentStatus.PICKED_UP.value: 4,
    ShipmentStatus.IN_TRANSIT.value: 5,
    ShipmentStatus.OUT_FOR_DELIVERY.value: 6,
    ShipmentStatus.DELIVERED.value: 7,
}

TERMINAL_SHIPMENT_STATUSES = {
    ShipmentStatus.DELIVERED.value,
    ShipmentStatus.RETURNED.value,
    ShipmentStatus.CANCELLED.value,
}

DISPATCH_SHIPMENT_STATUSES = {
    ShipmentStatus.PICKED_UP.value,
    ShipmentStatus.IN_TRANSIT.value,
    ShipmentStatus.OUT_FOR_DELIVERY.value,
}


class ShipmentService:
    @classmethod
    async def create_shipment_for_order(
        cls,
        db: AsyncSession,
        order: Order,
        order_item: Optional[OrderItem] = None,
        seller_type: str = "DEALER",
        partner_id: Optional[int] = None,
        dealer_id: Optional[UUID] = None,
        destination_hub_id: Optional[int] = None,
    ) -> Shipment:
        """
        Idempotently creates a Shipment in PENDING_FULFILLMENT state for an order.
        """
        existing_res = await db.execute(
            select(Shipment)
            .options(selectinload(Shipment.tracking_events))
            .where(Shipment.order_id == order.id)
        )
        existing = existing_res.scalar_one_or_none()
        if existing:
            return existing

        shipment = Shipment(
            order_id=order.id,
            order_item_id=order_item.id if order_item else None,
            seller_type=seller_type,
            partner_id=partner_id,
            dealer_id=dealer_id,
            destination_hub_id=destination_hub_id,
            courier_provider="MANUAL",
            shipment_status=ShipmentStatus.PENDING_FULFILLMENT.value,
        )
        db.add(shipment)
        await db.flush()

        db.add(
            ShipmentTrackingEvent(
                shipment_id=shipment.id,
                status=ShipmentStatus.PENDING_FULFILLMENT.value,
                remarks="Order confirmed and queued for seller fulfillment",
                event_source="SYSTEM",
            )
        )
        await db.flush()
        return shipment

    @classmethod
    async def _check_seller_access(
        cls,
        db: AsyncSession,
        shipment: Shipment,
        current_user: Any,
    ) -> None:
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        if is_customer:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Customers cannot modify seller shipments")

        is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]
        if is_admin:
            return

        if shipment.seller_type == "PARTNER":
            is_partner_staff = (
                current_user.partner_id is not None
                or str(current_user.role.value).startswith("partner")
            )
            if not is_partner_staff:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only partner or admin can manage Type A shipments")
            if current_user.partner_id and shipment.partner_id and current_user.partner_id != shipment.partner_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this partner's shipment")
            return

        # DEALER seller
        d_res = await db.execute(select(Dealer).where(Dealer.user_id == current_user.id))
        dealer = d_res.scalar_one_or_none()
        if not dealer and getattr(current_user, "dealer_id", None):
            d_res = await db.execute(select(Dealer).where(Dealer.id == current_user.dealer_id))
            dealer = d_res.scalar_one_or_none()
        if not dealer or dealer.id != shipment.dealer_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this dealer's shipment")

    @classmethod
    async def update_fulfillment_and_dispatch(
        cls,
        db: AsyncSession,
        shipment_id: UUID,
        current_user: Any,
        shipment_status: Optional[str] = None,
        delivery_method: Optional[str] = None,
        courier_provider: Optional[str] = None,
        courier_name: Optional[str] = None,
        awb_number: Optional[str] = None,
        tracking_url: Optional[str] = None,
        weight_kg: Optional[float] = None,
        dimensions: Optional[str] = None,
        package_notes: Optional[str] = None,
        estimated_delivery: Optional[datetime] = None,
        dispatched_at: Optional[datetime] = None,
        event_location: Optional[str] = None,
        remarks: Optional[str] = None,
        event_source: str = "MANUAL",
    ) -> Shipment:
        res = await db.execute(
            select(Shipment)
            .options(
                selectinload(Shipment.order).selectinload(Order.items),
                selectinload(Shipment.tracking_events),
            )
            .where(Shipment.id == shipment_id)
            .with_for_update()
        )
        shipment = res.scalar_one_or_none()
        if not shipment:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found")

        await cls._check_seller_access(db, shipment, current_user)

        order = shipment.order
        if order and order.status == OrderStatus.CANCELLED:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot update shipment for a cancelled order")

        if delivery_method:
            dm = delivery_method.strip().upper()
            if dm not in ("COURIER", "PARTNER_SELF_DELIVERY", "DEALER_SELF_DELIVERY"):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported delivery_method: {dm}")
            if dm == "PARTNER_SELF_DELIVERY" and shipment.seller_type != "PARTNER":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only partner Type A shipments support PARTNER_SELF_DELIVERY")
            if dm == "DEALER_SELF_DELIVERY" and shipment.seller_type != "DEALER":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only dealer Type B shipments support DEALER_SELF_DELIVERY")
            shipment.delivery_method = dm

        is_self_delivery = shipment.delivery_method in ("PARTNER_SELF_DELIVERY", "DEALER_SELF_DELIVERY")

        if is_self_delivery:
            default_self_label = "Partner Self-Delivery" if shipment.seller_type == "PARTNER" else "Dealer Self-Delivery"
            shipment.courier_provider = shipment.delivery_method
            shipment.courier_name = (courier_name or shipment.courier_name or default_self_label).strip()
            if awb_number is not None:
                shipment.awb_number = awb_number.strip() or None
            if tracking_url is not None:
                shipment.tracking_url = tracking_url.strip() or None
        elif courier_provider:
            adapter = CourierProviderRegistry.get_adapter(courier_provider)
            courier_res = await adapter.create_shipment({
                "courier_name": courier_name or shipment.courier_name,
                "awb_number": awb_number or shipment.awb_number,
                "tracking_url": tracking_url or shipment.tracking_url,
            })
            shipment.courier_provider = courier_res["courier_provider"]
            if courier_res.get("courier_name"):
                shipment.courier_name = courier_res["courier_name"]
            if courier_res.get("awb_number"):
                shipment.awb_number = courier_res["awb_number"]
            if courier_res.get("tracking_url"):
                shipment.tracking_url = courier_res["tracking_url"]
        else:
            if courier_name is not None:
                shipment.courier_name = courier_name.strip() or None
            if awb_number is not None:
                shipment.awb_number = awb_number.strip() or None
            if tracking_url is not None:
                shipment.tracking_url = tracking_url.strip() or None

        if weight_kg is not None:
            shipment.weight_kg = weight_kg
        if dimensions is not None:
            shipment.dimensions = dimensions
        if package_notes is not None:
            shipment.package_notes = package_notes
        if estimated_delivery is not None:
            shipment.estimated_delivery = estimated_delivery

        now_utc = datetime.now(timezone.utc)
        current_status = (shipment.shipment_status or ShipmentStatus.PENDING_FULFILLMENT.value).upper()
        requested_status = shipment_status.upper() if shipment_status else None
        target_status = requested_status or current_status

        if target_status not in [s.value for s in ShipmentStatus]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Invalid shipment status: {target_status}")

        status_changed = target_status != current_status
        if requested_status is not None:
            if status_changed:
                if current_status in TERMINAL_SHIPMENT_STATUSES:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Cannot transition shipment from terminal status {current_status} to {target_status}",
                    )
                current_rank = SHIPMENT_STATUS_RANK.get(current_status)
                target_rank = SHIPMENT_STATUS_RANK.get(target_status)
                if current_rank is not None and target_rank is not None and target_rank < current_rank:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Invalid backward shipment status transition: {current_status} -> {target_status}",
                    )
            elif target_status in DISPATCH_SHIPMENT_STATUSES or target_status in TERMINAL_SHIPMENT_STATUSES:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Shipment is already in {current_status} status",
                )

        # Require courier/AWB when dispatching ONLY for COURIER delivery
        if target_status in DISPATCH_SHIPMENT_STATUSES:
            if not is_self_delivery and (not shipment.courier_name or not shipment.awb_number):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Courier name and AWB/tracking number are required before dispatch",
                )
            if dispatched_at is not None:
                shipment.dispatched_at = dispatched_at
            elif not shipment.dispatched_at:
                shipment.dispatched_at = now_utc
            if not shipment.dispatched_by:
                shipment.dispatched_by = getattr(current_user, "id", None)

        if target_status == ShipmentStatus.DELIVERED.value and not shipment.delivered_at:
            shipment.delivered_at = now_utc

        shipment.shipment_status = target_status

        # Append immutable tracking event only when status actually advances (avoid duplicate events on arrangement saves)
        if status_changed:
            db.add(
                ShipmentTrackingEvent(
                    shipment_id=shipment.id,
                    status=target_status,
                    event_location=event_location,
                    remarks=remarks or f"Shipment updated to {target_status}",
                    event_source=event_source,
                    event_timestamp=now_utc,
                )
            )

        # Synchronize Order & OrderItem
        if order:
            mapped_order_status, mapped_item_status = SHIPMENT_TO_ORDER_STATUS.get(
                target_status, (order.status, "confirmed")
            )
            order.status = mapped_order_status
            if shipment.awb_number:
                order.tracking_number = shipment.awb_number
            if shipment.estimated_delivery:
                order.estimated_delivery = shipment.estimated_delivery
            if target_status == ShipmentStatus.DELIVERED.value and not order.delivered_at:
                order.delivered_at = now_utc

            # Trigger auction GST invoice generation strictly once when seller marks order PACKED
            if getattr(order, "is_auction_order", False) and target_status == ShipmentStatus.PACKED.value:
                from services.auction_service import AuctionService
                await AuctionService.ensure_auction_order_invoice(db, order)

            for item in order.items:
                item.status = mapped_item_status
                if shipment.courier_name:
                    item.courier_company = shipment.courier_name
                if shipment.awb_number:
                    item.tracking_number = shipment.awb_number
                if shipment.tracking_url:
                    item.tracking_url = shipment.tracking_url
                if shipment.dispatched_at and not item.dispatch_date:
                    item.dispatch_date = shipment.dispatched_at
                if shipment.estimated_delivery:
                    item.estimated_delivery = shipment.estimated_delivery
                if target_status == ShipmentStatus.DELIVERED.value and not item.delivered_at:
                    item.delivered_at = now_utc

        await db.commit()
        await db.refresh(shipment)
        return await cls.get_shipment_by_id(db, shipment.id)

    @classmethod
    async def process_tracking_webhook(
        cls,
        db: AsyncSession,
        provider_code: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Idempotently processes courier webhook tracking updates."""
        external_event_id = payload.get("event_id")
        if external_event_id:
            dup = await db.execute(
                select(ShipmentTrackingEvent).where(ShipmentTrackingEvent.external_event_id == str(external_event_id))
            )
            if dup.scalar_one_or_none():
                return {"status": "duplicate_ignored", "event_id": external_event_id}

        awb = payload.get("awb_number")
        shipment_id = payload.get("shipment_id")
        if shipment_id:
            res = await db.execute(
                select(Shipment).options(selectinload(Shipment.order).selectinload(Order.items)).where(Shipment.id == shipment_id).with_for_update()
            )
        elif awb:
            res = await db.execute(
                select(Shipment).options(selectinload(Shipment.order).selectinload(Order.items)).where(Shipment.awb_number == awb).with_for_update()
            )
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="awb_number or shipment_id required")

        shipment = res.scalar_one_or_none()
        if not shipment:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found")

        target_status = str(payload.get("status", "")).upper()
        if target_status not in [s.value for s in ShipmentStatus]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported shipment status: {target_status}")

        now_utc = datetime.now(timezone.utc)
        shipment.shipment_status = target_status
        if target_status in (ShipmentStatus.PICKED_UP.value, ShipmentStatus.IN_TRANSIT.value) and not shipment.dispatched_at:
            shipment.dispatched_at = now_utc
        if target_status == ShipmentStatus.DELIVERED.value and not shipment.delivered_at:
            shipment.delivered_at = now_utc

        db.add(
            ShipmentTrackingEvent(
                shipment_id=shipment.id,
                status=target_status,
                event_location=payload.get("location"),
                remarks=payload.get("remarks") or f"Webhook update from {provider_code}",
                event_source="WEBHOOK",
                external_event_id=str(external_event_id) if external_event_id else None,
                event_timestamp=now_utc,
            )
        )

        if shipment.order:
            mapped_order_status, mapped_item_status = SHIPMENT_TO_ORDER_STATUS.get(
                target_status, (shipment.order.status, "shipped")
            )
            shipment.order.status = mapped_order_status
            if target_status == ShipmentStatus.DELIVERED.value and not shipment.order.delivered_at:
                shipment.order.delivered_at = now_utc
            for item in shipment.order.items:
                item.status = mapped_item_status
                if target_status == ShipmentStatus.DELIVERED.value and not item.delivered_at:
                    item.delivered_at = now_utc

        await db.commit()
        return {"status": "processed", "shipment_id": str(shipment.id), "shipment_status": shipment.shipment_status}

    @classmethod
    async def confirm_type_a_receipt(
        cls,
        db: AsyncSession,
        order_id: int,
        current_user: Any,
        received_qty: Optional[int] = None,
        notes: Optional[str] = None,
        rejected_qty: Optional[int] = None,
        missing_qty: Optional[int] = None,
        discrepancy_notes: Optional[str] = None,
    ) -> Shipment:
        """
        Idempotent Type A Goods Receipt Confirmation by the winning Dealer.
        Credits ProductInventory at the dealer's destination hub ONLY upon confirmed receipt.
        """
        res = await db.execute(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.shipments).selectinload(Shipment.tracking_events))
            .where(Order.id == order_id)
            .with_for_update()
        )
        order = res.scalar_one_or_none()
        if not order:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        if not order.buyer_dealer_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not a Type A wholesale dealer order")

        is_admin = hasattr(current_user, "role") and current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]
        if not is_admin:
            d_res = await db.execute(select(Dealer).where(Dealer.user_id == current_user.id))
            dealer = d_res.scalar_one_or_none()
            if not dealer or dealer.id != order.buyer_dealer_id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to confirm receipt for this order")

        shipment = order.shipments[0] if order.shipments else None
        if not shipment:
            shipment = await cls.create_shipment_for_order(
                db=db,
                order=order,
                order_item=order.items[0] if order.items else None,
                seller_type="PARTNER",
                partner_id=order.partner_id,
                destination_hub_id=order.delivery_hub_id,
            )

        # Idempotent guard: never credit inventory twice
        if shipment.receipt_confirmed_at is not None:
            return await cls.get_shipment_by_id(db, shipment.id)

        if shipment.shipment_status in (
            ShipmentStatus.PENDING_FULFILLMENT.value,
            ShipmentStatus.READY_FOR_DISPATCH.value,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot confirm receipt before the partner dispatches the shipment",
            )

        order_item = order.items[0] if order.items else None
        if not order_item:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Order has no items")

        qty_to_credit = received_qty if received_qty is not None else order_item.quantity
        if qty_to_credit <= 0 or qty_to_credit > order_item.quantity:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Received quantity must be between 1 and {order_item.quantity}",
            )

        dest_hub_id = shipment.destination_hub_id or order.delivery_hub_id or order_item.hub_id
        if not dest_hub_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Destination delivery hub missing")

        # Verify hub belongs to winning dealer
        h_res = await db.execute(select(DeliveryHub).where(DeliveryHub.id == dest_hub_id))
        hub = h_res.scalar_one_or_none()
        if not hub or (hub.dealer_id and hub.dealer_id != order.buyer_dealer_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Destination hub does not belong to winning dealer")

        # Credit ProductInventory atomically
        inv_res = await db.execute(
            select(ProductInventory)
            .where(ProductInventory.product_id == order_item.product_id, ProductInventory.hub_id == dest_hub_id)
            .with_for_update()
        )
        dest_inv = inv_res.scalar_one_or_none()
        if dest_inv:
            stock_before = dest_inv.stock
            dest_inv.stock += qty_to_credit
            stock_after = dest_inv.stock
        else:
            stock_before = 0
            stock_after = qty_to_credit
            dest_inv = ProductInventory(hub_id=dest_hub_id, product_id=order_item.product_id, stock=qty_to_credit)
            db.add(dest_inv)

        db.add(
            StockMovement(
                product_id=order_item.product_id,
                movement_type=MovementType.RESTOCK,
                quantity=qty_to_credit,
                stock_before=stock_before,
                stock_after=stock_after,
                reference_id=order.id,
                reference_type="auction_winner_receipt",
                hub_id=dest_hub_id,
                user_id=getattr(current_user, "id", None),
                notes=notes or f"Dealer confirmed receipt of {qty_to_credit} units for Type A Order #{order.id} at Hub #{dest_hub_id}",
            )
        )

        now_utc = datetime.now(timezone.utc)
        ordered_qty = sum(i.quantity for i in order.items) if order.items else qty_to_credit
        rej = max(0, rejected_qty or 0)
        miss = max(0, missing_qty) if missing_qty is not None else max(0, ordered_qty - qty_to_credit - rej)

        shipment.shipment_status = ShipmentStatus.DELIVERED.value
        shipment.delivered_at = shipment.delivered_at or now_utc
        shipment.receipt_confirmed_at = now_utc
        shipment.receipt_confirmed_by = getattr(current_user, "id", None)
        shipment.ordered_qty = ordered_qty
        shipment.received_qty = qty_to_credit
        shipment.rejected_qty = rej
        shipment.missing_qty = miss
        shipment.discrepancy_notes = discrepancy_notes or (notes if qty_to_credit < ordered_qty else None)

        order.status = OrderStatus.COMPLETED
        order.delivered_at = order.delivered_at or now_utc
        for item in order.items:
            item.status = "delivered"
            item.delivered_at = item.delivered_at or now_utc

        db.add(
            ShipmentTrackingEvent(
                shipment_id=shipment.id,
                status=ShipmentStatus.DELIVERED.value,
                event_location=hub.city or hub.name,
                remarks=f"Dealer confirmed warehouse receipt ({qty_to_credit}/{order_item.quantity} units) at Hub #{dest_hub_id}",
                event_source="MANUAL",
                event_timestamp=now_utc,
            )
        )

        # Note: Type A settlement is NA per workbook (partner receives dealer order payment directly)

        await db.commit()
        return await cls.get_shipment_by_id(db, shipment.id)

    @classmethod
    async def record_delivery_exception(
        cls,
        db: AsyncSession,
        shipment_id: Any,
        current_user: Any,
        exception_type: str,
        responsible_party: str,
        reason: str,
        evidence: Optional[str] = None,
        apply_forfeiture: bool = False,
    ) -> Shipment:
        """
        Records a delivery exception/dispute on a shipment with responsible party and evidence.
        Deposit forfeiture is applied ONLY when exception_type is BUYER_REJECTION or BUYER_NON_RECEIPT
        and responsible_party is BUYER.
        """
        if not hasattr(current_user, "role") or current_user.role not in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
            # Allow partner staff on their own shipment to record exception (without forcing forfeiture unless admin/verified)
            if not getattr(current_user, "partner_id", None):
                raise HTTPException(status_code=403, detail="Only admin or partner staff can record delivery exceptions")

        allowed_types = {"BUYER_REJECTION", "BUYER_NON_RECEIPT", "COURIER_FAILURE", "PARTNER_DISPATCH_FAILURE", "DISPUTED"}
        allowed_parties = {"BUYER", "COURIER", "PARTNER", "UNKNOWN"}
        exc_type = (exception_type or "").upper()
        party = (responsible_party or "").upper()
        if exc_type not in allowed_types:
            raise HTTPException(status_code=400, detail=f"Invalid exception_type. Must be one of {sorted(allowed_types)}")
        if party not in allowed_parties:
            raise HTTPException(status_code=400, detail=f"Invalid responsible_party. Must be one of {sorted(allowed_parties)}")

        res = await db.execute(select(Shipment).where(Shipment.id == shipment_id).with_for_update())
        shipment = res.scalar_one_or_none()
        if not shipment:
            raise HTTPException(status_code=404, detail="Shipment not found")

        o_res = await db.execute(select(Order).where(Order.id == shipment.order_id))
        order = o_res.scalar_one_or_none()
        if not order or not order.is_auction_order:
            raise HTTPException(status_code=400, detail="Delivery exception forfeiture applies only to auction orders")

        if apply_forfeiture:
            if exc_type not in ("BUYER_REJECTION", "BUYER_NON_RECEIPT") or party != "BUYER":
                raise HTTPException(
                    status_code=400,
                    detail="Deposit forfeiture is only permitted for BUYER_REJECTION or BUYER_NON_RECEIPT with responsible_party=BUYER",
                )
            if not shipment.forfeiture_applied:
                from services.auction_service import AuctionService
                await AuctionService.forfeit_deposit_on_delivery_failure(db, order.id, reason=reason)
                shipment.forfeiture_applied = True

        now_utc = datetime.now(timezone.utc)
        shipment.exception_type = exc_type
        shipment.responsible_party = party
        shipment.exception_reason = reason
        shipment.exception_evidence = evidence
        shipment.exception_recorded_at = now_utc
        shipment.exception_recorded_by = getattr(current_user, "id", None)

        db.add(
            ShipmentTrackingEvent(
                shipment_id=shipment.id,
                status=shipment.shipment_status,
                remarks=f"Delivery exception ({exc_type}, party={party}): {reason}",
                event_source="SYSTEM_EXCEPTION",
                event_timestamp=now_utc,
            )
        )
        await db.commit()
        return await cls.get_shipment_by_id(db, shipment.id)

    @classmethod
    async def confirm_type_b_delivery(
        cls,
        db: AsyncSession,
        order_id: int,
        current_user: Any,
    ) -> Shipment:
        """Allows winning customer (or dealer/admin) to confirm Type B doorstep delivery."""
        res = await db.execute(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.shipments).selectinload(Shipment.tracking_events))
            .where(Order.id == order_id)
            .with_for_update()
        )
        order = res.scalar_one_or_none()
        if not order:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        if is_customer:
            if order.customer_id != current_user.id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this order")
        else:
            is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]
            if not is_admin:
                d_res = await db.execute(select(Dealer).where(Dealer.user_id == current_user.id))
                dealer = d_res.scalar_one_or_none()
                shipment_dealer = order.shipments[0].dealer_id if order.shipments else None
                if not dealer or dealer.id != shipment_dealer:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to confirm delivery")

        shipment = order.shipments[0] if order.shipments else None
        if not shipment:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found for this order")

        if shipment.receipt_confirmed_at is not None and shipment.shipment_status == ShipmentStatus.DELIVERED.value:
            return await cls.get_shipment_by_id(db, shipment.id)

        if shipment.shipment_status in (
            ShipmentStatus.PENDING_FULFILLMENT.value,
            ShipmentStatus.READY_FOR_DISPATCH.value,
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot confirm delivery before the seller dispatches the shipment",
            )

        now_utc = datetime.now(timezone.utc)
        shipment.shipment_status = ShipmentStatus.DELIVERED.value
        shipment.delivered_at = shipment.delivered_at or now_utc
        shipment.receipt_confirmed_at = now_utc
        shipment.received_qty = order.items[0].quantity if order.items else 0

        order.status = OrderStatus.DELIVERED
        order.delivered_at = order.delivered_at or now_utc
        for item in order.items:
            item.status = "delivered"
            item.delivered_at = item.delivered_at or now_utc

        db.add(
            ShipmentTrackingEvent(
                shipment_id=shipment.id,
                status=ShipmentStatus.DELIVERED.value,
                remarks="Delivery confirmed",
                event_source="MANUAL",
                event_timestamp=now_utc,
            )
        )

        await db.commit()
        return await cls.get_shipment_by_id(db, shipment.id)

    @classmethod
    async def get_shipment_by_id(cls, db: AsyncSession, shipment_id: UUID) -> Shipment:
        res = await db.execute(
            select(Shipment)
            .options(selectinload(Shipment.tracking_events))
            .where(Shipment.id == shipment_id)
        )
        s = res.scalar_one_or_none()
        if not s:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Shipment not found")
        return s

    @classmethod
    async def get_shipment_for_order(cls, db: AsyncSession, order_id: int) -> Optional[Shipment]:
        res = await db.execute(
            select(Shipment)
            .options(selectinload(Shipment.tracking_events))
            .where(Shipment.order_id == order_id)
        )
        return res.scalar_one_or_none()
