import enum
import uuid
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    ForeignKey,
    DateTime,
    JSON,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship, backref
from sqlalchemy.sql import func

from core.database import Base


class PartnerSettlementStatus(str, enum.Enum):
    PENDING_RECEIPT = "PENDING_RECEIPT"
    ELIGIBLE = "ELIGIBLE"
    PROCESSING = "PROCESSING"
    SETTLED = "SETTLED"
    ON_HOLD = "ON_HOLD"
    CANCELLED = "CANCELLED"


class PartnerSettlement(Base):
    """
    Type A (Partner -> Dealer) wholesale settlement ledger.
    Remains PENDING_RECEIPT until the winning dealer confirms goods receipt.
    """
    __tablename__ = "partner_settlements"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    settlement_number = Column(String(40), unique=True, index=True, nullable=False)

    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    auction_id = Column(UUID(as_uuid=True), ForeignKey("auctions.id", ondelete="SET NULL"), nullable=True, index=True)
    partner_id = Column(Integer, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=False, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id", ondelete="RESTRICT"), nullable=False, index=True)
    shipment_id = Column(UUID(as_uuid=True), ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True, index=True)

    ordered_qty = Column(Integer, nullable=False, default=0)
    accepted_qty = Column(Integer, nullable=False, default=0)

    gross_order_amount = Column(Float, nullable=False, default=0.0)
    platform_commission = Column(Float, nullable=False, default=0.0)
    platform_fees = Column(Float, nullable=False, default=0.0)
    fee_gst = Column(Float, nullable=False, default=0.0)
    total_deductions = Column(Float, nullable=False, default=0.0)
    net_settlement_amount = Column(Float, nullable=False, default=0.0)

    eligibility_status = Column(
        String(30),
        nullable=False,
        default=PartnerSettlementStatus.PENDING_RECEIPT.value,
        index=True,
    )

    receipt_confirmed_at = Column(DateTime(timezone=True), nullable=True)
    receipt_confirmed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    payment_reference = Column(String(120), nullable=True, index=True)
    payment_notes = Column(String(500), nullable=True)
    paid_at = Column(DateTime(timezone=True), nullable=True)
    paid_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    calculation_snapshot = Column(JSON, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("order_id", name="uq_partner_settlement_order_id"),
    )

    order = relationship("Order", backref=backref("partner_settlement", uselist=False))
    auction = relationship("Auction")
    partner = relationship("Partner")
    dealer = relationship("Dealer")
    shipment = relationship("Shipment")
