from sqlalchemy import (
    Column,
    Integer,
    String,
    Numeric,
    DateTime,
    ForeignKey,
    Boolean,
    Text,
    JSON,
    Enum as SQLEnum,
    CheckConstraint,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
import uuid
from datetime import datetime, timezone, timedelta
import enum

from core.database import Base


class AuctionType(str, enum.Enum):
    PARTNER_TO_DEALER = "PARTNER_TO_DEALER"
    DEALER_TO_CUSTOMER = "DEALER_TO_CUSTOMER"


class AuctionStatus(str, enum.Enum):
    SCHEDULED = "SCHEDULED"
    PUBLISHED = "PUBLISHED"
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class BidderType(str, enum.Enum):
    DEALER = "DEALER"
    CUSTOMER = "CUSTOMER"


class BidForType(str, enum.Enum):
    PERSONAL = "PERSONAL"
    BUSINESS = "BUSINESS"


class DepositPaymentStatus(str, enum.Enum):
    FREE = "FREE"
    PENDING = "PENDING"
    PAID = "PAID"
    REFUND_PENDING = "REFUND_PENDING"
    REFUNDED = "REFUNDED"
    REFUND_FAILED = "REFUND_FAILED"
    FORFEITED = "FORFEITED"


class RegistrationStatus(str, enum.Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class BidStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    OUTBID = "OUTBID"
    ALLOCATED = "ALLOCATED"
    LOST = "LOST"
    CANCELLED = "CANCELLED"


class WinnerPaymentStatus(str, enum.Enum):
    PENDING = "PENDING"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    PAID = "PAID"
    DEFAULTED = "DEFAULTED"
    CANCELLED = "CANCELLED"


class Auction(Base):
    __tablename__ = "auctions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    auction_type = Column(SQLEnum(AuctionType, name="unified_auction_type"), nullable=False, index=True)
    
    # Creator details
    creator_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    creator_role = Column(String(50), nullable=False)
    partner_id = Column(Integer, ForeignKey("partners.id"), nullable=True, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id"), nullable=True, index=True)
    
    # Basic information
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    terms_and_conditions = Column(Text, nullable=True)
    
    # Catalog reference
    product_id = Column(UUID(as_uuid=True), ForeignKey("products.id"), nullable=False, index=True)
    hub_id = Column(Integer, ForeignKey("delivery_hubs.id"), nullable=True, index=True)
    
    # Quantities
    total_qty = Column(Integer, nullable=False)
    min_bid_qty = Column(Integer, nullable=False, default=1)
    
    # Pricing
    mrp_per_unit = Column(Numeric(12, 2), nullable=False)
    min_bid_price = Column(Numeric(12, 2), nullable=False)
    bid_increment = Column(Numeric(12, 2), nullable=False, default=10.00)
    current_highest_bid = Column(Numeric(12, 2), nullable=False, default=0.00)
    
    # Deposit rules
    deposit_enabled = Column(Boolean, nullable=False, default=False)
    deposit_amount = Column(Numeric(12, 2), nullable=False, default=0.00)  # Deposit per unit
    balance_payment_period_days = Column(Integer, nullable=False, default=15)
    
    # Timing
    scheduled_start_time = Column(DateTime(timezone=True), nullable=False)
    scheduled_end_time = Column(DateTime(timezone=True), nullable=False)
    publication_time = Column(DateTime(timezone=True), nullable=True)
    
    # Lifecycle
    status = Column(SQLEnum(AuctionStatus, name="unified_auction_status"), nullable=False, default=AuctionStatus.SCHEDULED, index=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("total_qty > 0", name="ck_auctions_total_qty_pos"),
        CheckConstraint("min_bid_qty > 0", name="ck_auctions_min_bid_qty_pos"),
        CheckConstraint("min_bid_qty <= total_qty", name="ck_auctions_min_bid_qty_le_total"),
        CheckConstraint("mrp_per_unit > 0", name="ck_auctions_mrp_pos"),
        CheckConstraint("min_bid_price > 0", name="ck_auctions_min_bid_price_pos"),
        CheckConstraint("bid_increment > 0", name="ck_auctions_bid_increment_pos"),
        CheckConstraint("deposit_amount >= 0", name="ck_auctions_deposit_amount_nonneg"),
        CheckConstraint("balance_payment_period_days > 0", name="ck_auctions_balance_period_pos"),
        CheckConstraint("scheduled_start_time < scheduled_end_time", name="ck_auctions_scheduled_time_order"),
    )

    # Relationships
    product = relationship("Product")
    partner = relationship("Partner")
    dealer = relationship("Dealer")
    hub = relationship("DeliveryHub")
    registrations = relationship("UnifiedAuctionRegistration", back_populates="auction", cascade="all, delete-orphan")
    bids = relationship("UnifiedAuctionBid", back_populates="auction", cascade="all, delete-orphan")
    snapshots = relationship("AuctionAllocationSnapshot", back_populates="auction", cascade="all, delete-orphan")
    winners = relationship("AuctionWinner", back_populates="auction", cascade="all, delete-orphan")

    def can_edit(self) -> bool:
        """Only scheduled auctions can be edited."""
        return self.status == AuctionStatus.SCHEDULED

    def can_cancel(self) -> bool:
        """Only scheduled and published auctions can be cancelled. Active auctions cannot be cancelled."""
        return self.status in (AuctionStatus.SCHEDULED, AuctionStatus.PUBLISHED)

    def can_bid(self) -> bool:
        """Bidding is only permitted on active auctions."""
        return self.status == AuctionStatus.ACTIVE

    def calculate_deposit(self, requested_qty: int) -> dict:
        """
        Calculates deposit amount + 18% GST for requested quantity.
        Returns dict with base_deposit, gst_amount, total_deposit.
        """
        if not self.deposit_enabled or float(self.deposit_amount or 0) <= 0:
            return {"deposit_amount": 0.0, "gst_amount": 0.0, "total_deposit": 0.0}
        
        base_deposit = round(float(self.deposit_amount) * requested_qty, 2)
        gst = round(base_deposit * 0.18, 2)
        total = round(base_deposit + gst, 2)
        return {
            "deposit_amount": base_deposit,
            "gst_amount": gst,
            "total_deposit": total
        }


class UnifiedAuctionRegistration(Base):
    __tablename__ = "unified_auction_registrations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    auction_id = Column(UUID(as_uuid=True), ForeignKey("auctions.id", ondelete="CASCADE"), nullable=False, index=True)
    
    bidder_type = Column(SQLEnum(BidderType, name="unified_bidder_type"), nullable=False, index=True)
    bidder_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    customer_id = Column(Integer, ForeignKey("customer_users.id"), nullable=True, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id"), nullable=True, index=True)
    
    requested_qty = Column(Integer, nullable=False)
    
    # Profile & Billing context
    bid_for = Column(SQLEnum(BidForType, name="unified_bid_for_type"), nullable=True)  # Applicable to customers: PERSONAL or BUSINESS
    company_name = Column(String(255), nullable=True)
    gst_number = Column(String(15), nullable=True)
    
    # Delivery locations
    delivery_address_id = Column(Integer, ForeignKey("addresses.id"), nullable=True, index=True)  # Customer delivery address
    delivery_hub_id = Column(Integer, ForeignKey("delivery_hubs.id"), nullable=True, index=True)  # Dealer selected HUB
    
    # Financials
    deposit_amount = Column(Numeric(12, 2), nullable=False, default=0.00)
    gst_amount = Column(Numeric(12, 2), nullable=False, default=0.00)
    total_deposit_paid = Column(Numeric(12, 2), nullable=False, default=0.00)
    
    # Status
    deposit_status = Column(SQLEnum(DepositPaymentStatus, name="unified_deposit_payment_status"), nullable=False, default=DepositPaymentStatus.FREE, index=True)
    registration_status = Column(SQLEnum(RegistrationStatus, name="unified_registration_status"), nullable=False, default=RegistrationStatus.CONFIRMED, index=True)
    payment_id = Column(Integer, ForeignKey("payments.id"), nullable=True, index=True)
    
    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("requested_qty > 0", name="ck_auction_reg_requested_qty_pos"),
        CheckConstraint("deposit_amount >= 0", name="ck_auction_reg_deposit_nonneg"),
        CheckConstraint("gst_amount >= 0", name="ck_auction_reg_gst_nonneg"),
        CheckConstraint("total_deposit_paid >= 0", name="ck_auction_reg_total_deposit_nonneg"),
        UniqueConstraint("auction_id", "customer_id", name="uq_unified_auction_reg_customer"),
        UniqueConstraint("auction_id", "dealer_id", name="uq_unified_auction_reg_dealer"),
    )

    # Relationships
    auction = relationship("Auction", back_populates="registrations")
    customer = relationship("CustomerUser")
    dealer = relationship("Dealer")
    delivery_address = relationship("Address")
    delivery_hub = relationship("DeliveryHub")
    payment = relationship("Payment", foreign_keys=[payment_id])
    bids = relationship("UnifiedAuctionBid", back_populates="registration", cascade="all, delete-orphan")

    def is_confirmed(self) -> bool:
        return self.registration_status == RegistrationStatus.CONFIRMED

    def can_participate(self) -> bool:
        return (
            self.registration_status == RegistrationStatus.CONFIRMED
            and self.deposit_status in (DepositPaymentStatus.FREE, DepositPaymentStatus.PAID)
        )


class UnifiedAuctionBid(Base):
    __tablename__ = "unified_auction_bids"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    auction_id = Column(UUID(as_uuid=True), ForeignKey("auctions.id", ondelete="CASCADE"), nullable=False, index=True)
    registration_id = Column(UUID(as_uuid=True), ForeignKey("unified_auction_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    
    bidder_type = Column(SQLEnum(BidderType, name="unified_bidder_type"), nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customer_users.id"), nullable=True, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id"), nullable=True, index=True)
    
    bid_amount = Column(Numeric(12, 2), nullable=False)
    bid_qty = Column(Integer, nullable=False)
    allocated_qty = Column(Integer, nullable=False, default=0)
    
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    is_winning = Column(Boolean, nullable=False, default=False, index=True)
    status = Column(SQLEnum(BidStatus, name="unified_bid_status"), nullable=False, default=BidStatus.ACTIVE, index=True)
    
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("bid_amount > 0", name="ck_auction_bids_amount_pos"),
        CheckConstraint("bid_qty > 0", name="ck_auction_bids_qty_pos"),
        CheckConstraint("allocated_qty >= 0", name="ck_auction_bids_allocated_qty_nonneg"),
        CheckConstraint("allocated_qty <= bid_qty", name="ck_auction_bids_allocated_le_bid"),
    )

    # Relationships
    auction = relationship("Auction", back_populates="bids")
    registration = relationship("UnifiedAuctionRegistration", back_populates="bids")
    customer = relationship("CustomerUser")
    dealer = relationship("Dealer")
    order = relationship("Order", foreign_keys=[order_id])


class AuctionAllocationSnapshot(Base):
    __tablename__ = "auction_allocation_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    auction_id = Column(UUID(as_uuid=True), ForeignKey("auctions.id", ondelete="CASCADE"), nullable=False, index=True)
    trigger_bid_id = Column(UUID(as_uuid=True), ForeignKey("unified_auction_bids.id", ondelete="SET NULL"), nullable=True, index=True)
    trigger_event = Column(String(50), nullable=False, default="NEW_BID")
    
    total_available_qty = Column(Integer, nullable=False)
    total_allocated_qty = Column(Integer, nullable=False)
    allocation_data = Column(JSON, nullable=False)  # Immutable snapshot list of allocations
    is_final = Column(Boolean, nullable=False, default=False)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    # Relationships
    auction = relationship("Auction", back_populates="snapshots")
    trigger_bid = relationship("UnifiedAuctionBid")


class AuctionWinner(Base):
    __tablename__ = "auction_winners"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    auction_id = Column(UUID(as_uuid=True), ForeignKey("auctions.id", ondelete="CASCADE"), nullable=False, index=True)
    bid_id = Column(UUID(as_uuid=True), ForeignKey("unified_auction_bids.id", ondelete="CASCADE"), nullable=False, index=True)
    registration_id = Column(UUID(as_uuid=True), ForeignKey("unified_auction_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    
    bidder_type = Column(SQLEnum(BidderType, name="unified_bidder_type"), nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customer_users.id"), nullable=True, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id"), nullable=True, index=True)
    
    winning_bid_price = Column(Numeric(12, 2), nullable=False)
    allocated_qty = Column(Integer, nullable=False)
    taxable_amount = Column(Numeric(12, 2), nullable=True)
    gst_rate = Column(Numeric(6, 2), nullable=True)
    gst_amount = Column(Numeric(12, 2), nullable=True)
    cgst_amount = Column(Numeric(12, 2), nullable=True)
    sgst_amount = Column(Numeric(12, 2), nullable=True)
    igst_amount = Column(Numeric(12, 2), nullable=True)
    is_inter_state = Column(Boolean, nullable=True)
    total_payable = Column(Numeric(12, 2), nullable=False)
    deposit_applied = Column(Numeric(12, 2), nullable=False, default=0.00)
    balance_payable = Column(Numeric(12, 2), nullable=False)
    balance_paid = Column(Numeric(12, 2), nullable=False, default=0.00)
    
    balance_payment_deadline = Column(DateTime(timezone=True), nullable=False)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    
    payment_status = Column(SQLEnum(WinnerPaymentStatus, name="unified_winner_payment_status"), nullable=False, default=WinnerPaymentStatus.PENDING, index=True)
    is_defaulted = Column(Boolean, nullable=False, default=False, index=True)
    deposit_forfeited = Column(Boolean, nullable=False, default=False)
    defaulted_at = Column(DateTime(timezone=True), nullable=True)
    
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("allocated_qty > 0", name="ck_auction_winners_allocated_qty_pos"),
        CheckConstraint("winning_bid_price > 0", name="ck_auction_winners_winning_price_pos"),
        CheckConstraint("total_payable > 0", name="ck_auction_winners_total_payable_pos"),
        CheckConstraint("deposit_applied >= 0", name="ck_auction_winners_deposit_applied_nonneg"),
        CheckConstraint("balance_payable >= 0", name="ck_auction_winners_balance_payable_nonneg"),
        CheckConstraint("balance_paid >= 0", name="ck_auction_winners_balance_paid_nonneg"),
    )

    # Relationships
    auction = relationship("Auction", back_populates="winners")
    bid = relationship("UnifiedAuctionBid")
    registration = relationship("UnifiedAuctionRegistration")
    customer = relationship("CustomerUser")
    dealer = relationship("Dealer")
    order = relationship("Order", foreign_keys=[order_id])
    forfeiture_receipt = relationship("AuctionForfeitureReceipt", back_populates="winner", uselist=False)


class AuctionForfeitureReceipt(Base):
    __tablename__ = "auction_forfeiture_receipts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    receipt_number = Column(String, unique=True, nullable=False, index=True)
    winner_id = Column(
        UUID(as_uuid=True),
        ForeignKey("auction_winners.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    auction_id = Column(UUID(as_uuid=True), ForeignKey("auctions.id", ondelete="CASCADE"), nullable=False, index=True)
    registration_id = Column(UUID(as_uuid=True), ForeignKey("unified_auction_registrations.id"), nullable=False)
    deposit_payment_id = Column(Integer, ForeignKey("payments.id"), nullable=True)

    deposit_transaction_id = Column(String, nullable=True)
    deposit_payment_date = Column(DateTime(timezone=True), nullable=True)
    deposit_amount_received = Column(Numeric(12, 2), nullable=False)
    outstanding_balance_unpaid = Column(Numeric(12, 2), nullable=False)
    balance_payment_deadline = Column(DateTime(timezone=True), nullable=False)
    defaulted_at = Column(DateTime(timezone=True), nullable=False)
    forfeited_amount = Column(Numeric(12, 2), nullable=False)
    forfeiture_status = Column(String, nullable=False, default="FORFEITED")

    winner_name = Column(String, nullable=True)
    winner_identifier = Column(String, nullable=True)
    auction_title = Column(String, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    winner = relationship("AuctionWinner", back_populates="forfeiture_receipt")
    auction = relationship("Auction")
    registration = relationship("UnifiedAuctionRegistration")


# Backward-compatible aliases for developers importing from models.auction
AuctionRegistration = UnifiedAuctionRegistration
AuctionBid = UnifiedAuctionBid
