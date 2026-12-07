import enum
import uuid
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    ForeignKey,
    DateTime,
    Text,
    Boolean,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from core.database import Base


class ShipmentStatus(str, enum.Enum):
    PENDING_FULFILLMENT = "PENDING_FULFILLMENT"
    PROCESSING = "PROCESSING"
    PACKED = "PACKED"
    READY_FOR_DISPATCH = "READY_FOR_DISPATCH"
    SHIPMENT_CREATED = "SHIPMENT_CREATED"
    PICKUP_SCHEDULED = "PICKUP_SCHEDULED"
    PICKED_UP = "PICKED_UP"
    IN_TRANSIT = "IN_TRANSIT"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    DELIVERY_FAILED = "DELIVERY_FAILED"
    RETURN_TO_ORIGIN = "RETURN_TO_ORIGIN"
    RETURNED = "RETURNED"
    CANCELLED = "CANCELLED"


class Shipment(Base):
    __tablename__ = "shipments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    order_item_id = Column(Integer, ForeignKey("order_items.id", ondelete="SET NULL"), nullable=True, index=True)

    seller_type = Column(String(20), nullable=False, default="DEALER")  # PARTNER | DEALER
    partner_id = Column(Integer, ForeignKey("partners.id", ondelete="SET NULL"), nullable=True, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id", ondelete="SET NULL"), nullable=True, index=True)
    destination_hub_id = Column(Integer, ForeignKey("delivery_hubs.id", ondelete="SET NULL"), nullable=True, index=True)

    courier_provider = Column(String(50), nullable=False, default="MANUAL")
    delivery_method = Column(String(40), nullable=False, default="COURIER")  # COURIER | PARTNER_SELF_DELIVERY
    courier_name = Column(String(120), nullable=True)
    awb_number = Column(String(120), nullable=True, index=True)
    tracking_url = Column(String(500), nullable=True)
    label_url = Column(String(500), nullable=True)

    shipment_status = Column(String(40), nullable=False, default=ShipmentStatus.PENDING_FULFILLMENT.value, index=True)
    weight_kg = Column(Float, nullable=True)
    dimensions = Column(String(100), nullable=True)
    package_notes = Column(String(500), nullable=True)
    shipping_charge = Column(Float, nullable=False, default=0.0)

    dispatched_at = Column(DateTime(timezone=True), nullable=True)
    dispatched_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    estimated_delivery = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)

    receipt_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    receipt_confirmed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    received_qty = Column(Integer, nullable=False, default=0)
    ordered_qty = Column(Integer, nullable=False, default=0)
    rejected_qty = Column(Integer, nullable=False, default=0)
    missing_qty = Column(Integer, nullable=False, default=0)
    discrepancy_notes = Column(Text, nullable=True)

    # Delivery exception & responsible-party tracking (for Type A forfeiture policy)
    exception_type = Column(String(40), nullable=True)
    responsible_party = Column(String(30), nullable=True)
    exception_reason = Column(Text, nullable=True)
    exception_evidence = Column(Text, nullable=True)
    exception_recorded_at = Column(DateTime(timezone=True), nullable=True)
    exception_recorded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    forfeiture_applied = Column(Boolean, nullable=False, default=False)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    order = relationship("Order", backref="shipments")
    order_item = relationship("OrderItem", backref="shipments")
    partner = relationship("Partner")
    dealer = relationship("Dealer")
    destination_hub = relationship("DeliveryHub")
    tracking_events = relationship(
        "ShipmentTrackingEvent",
        back_populates="shipment",
        cascade="all, delete-orphan",
        order_by="ShipmentTrackingEvent.event_timestamp.asc()",
    )


class ShipmentTrackingEvent(Base):
    __tablename__ = "shipment_tracking_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    shipment_id = Column(UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(40), nullable=False, index=True)
    event_location = Column(String(255), nullable=True)
    remarks = Column(String(500), nullable=True)
    event_source = Column(String(40), nullable=False, default="SYSTEM")  # SYSTEM | MANUAL | COURIER_API | WEBHOOK
    external_event_id = Column(String(120), unique=True, nullable=True, index=True)
    event_timestamp = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    shipment = relationship("Shipment", back_populates="tracking_events")
