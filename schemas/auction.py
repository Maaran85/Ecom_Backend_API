from uuid import UUID
from datetime import datetime
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, ConfigDict, Field, field_validator
import enum

from models.auction import AuctionType, AuctionStatus


class AuctionTypeEnum(str, enum.Enum):
    PARTNER_TO_DEALER = "PARTNER_TO_DEALER"
    DEALER_TO_CUSTOMER = "DEALER_TO_CUSTOMER"


class AuctionStatusEnum(str, enum.Enum):
    SCHEDULED = "SCHEDULED"
    PUBLISHED = "PUBLISHED"
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class BidderTypeEnum(str, enum.Enum):
    DEALER = "DEALER"
    CUSTOMER = "CUSTOMER"


class BidForTypeEnum(str, enum.Enum):
    PERSONAL = "PERSONAL"
    BUSINESS = "BUSINESS"


class DepositPaymentStatusEnum(str, enum.Enum):
    FREE = "FREE"
    PENDING = "PENDING"
    PAID = "PAID"
    REFUNDED = "REFUNDED"
    FORFEITED = "FORFEITED"


class RegistrationStatusEnum(str, enum.Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class DepositCalculationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    deposit_amount: float
    gst_amount: float
    total_deposit: float
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    igst_amount: Optional[float] = None
    is_inter_state: Optional[bool] = None


class AuctionCreate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    title: str = Field(..., min_length=1, max_length=255, description="Auction name")
    description: Optional[str] = Field(None, description="Detailed auction description")
    terms_and_conditions: Optional[str] = Field(None, description="Terms and conditions")
    auction_type: AuctionTypeEnum = Field(..., description="PARTNER_TO_DEALER or DEALER_TO_CUSTOMER")
    product_id: UUID = Field(..., description="Core product identifier")
    hub_id: Optional[int] = Field(None, description="Optional delivery hub location ID")
    
    total_qty: int = Field(..., gt=0, description="Total auction quantity")
    min_bid_qty: int = Field(1, gt=0, description="Minimum order quantity (MOQ)")
    
    mrp_per_unit: float = Field(..., gt=0, description="MRP per unit")
    min_bid_price: float = Field(..., gt=0, description="Minimum bid price per unit")
    bid_increment: float = Field(10.00, gt=0, description="Increment price")
    
    deposit_enabled: bool = Field(False, description="Whether registration deposit is required")
    deposit_amount: float = Field(0.00, ge=0, description="Deposit amount per unit")
    balance_payment_period_days: int = Field(15, gt=0, description="Balance payment period (default 15 days)")
    
    scheduled_start_time: datetime = Field(..., description="Scheduled start date/time (UTC)")
    scheduled_end_time: datetime = Field(..., description="Scheduled end date/time (UTC)")
    
    # Optional tenant identifiers for Admin role creators
    partner_id: Optional[int] = None
    dealer_id: Optional[UUID] = None

    @field_validator("min_bid_qty")
    @classmethod
    def validate_min_qty(cls, v, info):
        total = info.data.get("total_qty")
        if total is not None and v > total:
            raise ValueError("Minimum order quantity cannot exceed total auction quantity")
        return v

    @field_validator("min_bid_price")
    @classmethod
    def validate_min_bid_price(cls, v, info):
        mrp = info.data.get("mrp_per_unit")
        if mrp is not None and v > mrp:
            raise ValueError("Minimum bid price cannot exceed MRP per unit")
        return v

    @field_validator("scheduled_end_time")
    @classmethod
    def validate_end_time(cls, v, info):
        start = info.data.get("scheduled_start_time")
        if start is not None and v <= start:
            raise ValueError("Scheduled end time must be after scheduled start time")
        return v

    @field_validator("deposit_amount")
    @classmethod
    def validate_deposit(cls, v, info):
        deposit_enabled = info.data.get("deposit_enabled")
        if deposit_enabled and v <= 0:
            raise ValueError("Deposit amount must be greater than zero when deposit is enabled")
        return v


class AuctionUpdate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    title: Optional[str] = Field(None, min_length=1, max_length=255)
    description: Optional[str] = None
    terms_and_conditions: Optional[str] = None
    product_id: Optional[UUID] = None
    hub_id: Optional[int] = None
    
    total_qty: Optional[int] = Field(None, gt=0)
    min_bid_qty: Optional[int] = Field(None, gt=0)
    
    mrp_per_unit: Optional[float] = Field(None, gt=0)
    min_bid_price: Optional[float] = Field(None, gt=0)
    bid_increment: Optional[float] = Field(None, gt=0)
    
    deposit_enabled: Optional[bool] = None
    deposit_amount: Optional[float] = Field(None, ge=0)
    balance_payment_period_days: Optional[int] = Field(None, gt=0)
    
    scheduled_start_time: Optional[datetime] = None
    scheduled_end_time: Optional[datetime] = None


class AuctionCancelRequest(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    reason: Optional[str] = Field(None, max_length=500, description="Reason for auction cancellation")


class AuctionListItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    description: Optional[str] = None
    auction_type: AuctionTypeEnum
    product_id: UUID
    product_name: Optional[str] = None
    product_image: Optional[str] = None
    product_unit: Optional[str] = "units"
    hub_id: Optional[int] = None
    hub_name: Optional[str] = None
    
    total_qty: int
    min_bid_qty: int
    mrp_per_unit: float
    min_bid_price: float
    bid_increment: float
    current_highest_bid: float
    
    deposit_enabled: bool
    deposit_amount: float
    balance_payment_period_days: int
    
    scheduled_start_time: datetime
    scheduled_end_time: datetime
    publication_time: Optional[datetime] = None
    
    status: AuctionStatusEnum
    registered_bidder_count: int = 0
    available_actions: List[str] = []
    my_registration_status: Optional[str] = None
    my_deposit_status: Optional[str] = None
    my_winning_qty: Optional[int] = None
    my_winning_bid_amount: Optional[float] = None
    my_winner_payment_status: Optional[str] = None
    my_balance_payable: Optional[float] = None
    my_balance_payment_deadline: Optional[datetime] = None
    my_is_defaulted: Optional[bool] = None
    my_total_payable: Optional[float] = None
    my_deposit_applied: Optional[float] = None
    my_winner_id: Optional[UUID] = None
    my_order_id: Optional[int] = None
    created_at: datetime


class AuctionDetailResponse(AuctionListItemResponse):
    terms_and_conditions: Optional[str] = None
    creator_role: Optional[str] = None
    creator_id: Optional[int] = None
    partner_id: Optional[int] = None
    dealer_id: Optional[UUID] = None
    
    deposit_calculation_sample: Optional[DepositCalculationResponse] = None
    product_details: Optional[Dict[str, Any]] = None
    hub_details: Optional[Dict[str, Any]] = None
    updated_at: Optional[datetime] = None


class RegistrationHubOption(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    city: Optional[str] = None
    state: Optional[str] = None
    state_id: Optional[int] = None
    address: str
    pincode: Optional[str] = None


class RegistrationAddressOption(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    phone: str
    address_line1: str
    address_line2: Optional[str] = None
    city: str
    state_id: int
    state_name: Optional[str] = None
    pincode: str
    address_type: str
    is_default: bool
    company_name: Optional[str] = None
    gst_number: Optional[str] = None


class RegistrationOptionsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    eligible: bool
    ineligible_reason: Optional[str] = None
    auction_id: UUID
    auction_type: AuctionTypeEnum
    status: AuctionStatusEnum
    min_bid_qty: int
    total_qty: int
    deposit_enabled: bool
    deposit_amount_per_unit: float
    is_business_profile: Optional[bool] = None
    company_name: Optional[str] = None
    gst_number: Optional[str] = None
    available_hubs: Optional[List[RegistrationHubOption]] = None
    available_addresses: Optional[List[RegistrationAddressOption]] = None
    deposit_preview: Optional[DepositCalculationResponse] = None


class AuctionRegistrationCreate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    requested_qty: int = Field(..., gt=0, description="Requested bidding quantity")
    bid_for: Optional[BidForTypeEnum] = Field(None, description="Required for Type B: PERSONAL or BUSINESS")
    delivery_address_id: Optional[int] = Field(None, description="Required for Type B: Customer delivery address ID")
    delivery_hub_id: Optional[int] = Field(None, description="Required for Type A: Dealer delivery hub ID")


class PaymentIntentInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    payment_id: int
    order_id: Optional[str] = None
    transaction_id: str
    amount: float
    amount_paise: Optional[int] = None
    currency: str = "INR"
    gateway: str = "Razorpay"
    payment_url: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    key_id: Optional[str] = None


class AuctionRegistrationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    auction_id: UUID
    bidder_type: BidderTypeEnum
    bidder_user_id: Optional[int] = None
    customer_id: Optional[int] = None
    dealer_id: Optional[UUID] = None
    requested_qty: int
    bid_for: Optional[str] = None
    company_name: Optional[str] = None
    gst_number: Optional[str] = None
    delivery_address_id: Optional[int] = None
    delivery_hub_id: Optional[int] = None
    deposit_amount: float
    gst_amount: float
    total_deposit_paid: float
    deposit_status: DepositPaymentStatusEnum
    registration_status: RegistrationStatusEnum
    payment_id: Optional[int] = None
    created_at: datetime
    payment_intent: Optional[PaymentIntentInfo] = None


class AuctionRegistrationPaymentVerify(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    payment_id: Optional[int] = None
    simulate_success: Optional[bool] = None
    gateway: Optional[str] = None
    transaction_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_payment_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


class CreatorRegistrationListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    registration_id: UUID
    registered_at: datetime
    bidder_type: BidderTypeEnum
    bidder_display_name: str
    business_name: Optional[str] = None
    delivery_location: str
    bid_for: Optional[str] = None
    company_name: Optional[str] = None
    gst_number: Optional[str] = None
    requested_qty: int
    deposit_amount: float
    gst_amount: float
    total_deposit_paid: float
    deposit_status: DepositPaymentStatusEnum
    registration_status: RegistrationStatusEnum


class AuctionBidCreate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bid_amount: float = Field(..., gt=0, description="Unit bid price in INR")
    bid_qty: Optional[int] = Field(None, gt=0, description="Quantity to bid for (defaults to registered quantity)")


class AuctionBidResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    auction_id: UUID
    registration_id: UUID
    bidder_type: BidderTypeEnum
    bid_amount: float
    bid_qty: int
    allocated_qty: int
    is_active: bool
    is_winning: bool
    status: str
    created_at: datetime


class MyBidAllocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    auction_id: UUID
    registration_id: UUID
    requested_qty: int
    active_bid: Optional[AuctionBidResponse] = None
    allocated_qty: int
    is_winning: bool
    total_payable_estimate: float
    bidding_history: List[AuctionBidResponse] = []
    # Winner outcome fields (populated especially upon or after auction close)
    auction_status: Optional[str] = None
    winner_id: Optional[UUID] = None
    balance_payment_deadline: Optional[datetime] = None
    total_payable: Optional[float] = None
    taxable_amount: Optional[float] = None
    gst_rate: Optional[float] = None
    gst_amount: Optional[float] = None
    cgst_rate: Optional[float] = None
    sgst_rate: Optional[float] = None
    igst_rate: Optional[float] = None
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    igst_amount: Optional[float] = None
    is_inter_state: Optional[bool] = None
    balance_payable: Optional[float] = None
    balance_paid: Optional[float] = None
    deposit_applied: Optional[float] = None
    deposit_refund_status: Optional[str] = None
    winner_payment_status: Optional[str] = None
    order_id: Optional[int] = None
    winning_bid_price: Optional[float] = None
    deposit_paid: Optional[float] = None
    deposit_status: Optional[str] = None
    order_number: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_status: Optional[str] = None
    forfeiture_receipt_number: Optional[str] = None
    forfeiture_status: Optional[str] = None
    outcome_status: Optional[str] = None


class PublicAuctionLiveStateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    auction_id: UUID
    status: AuctionStatusEnum
    total_qty: int
    min_bid_price: float
    mrp_per_unit: float
    bid_increment: float
    highest_bid_price: Optional[float] = None
    next_min_bid_price: float
    total_active_bids: int
    total_allocated_qty: int
    remaining_unallocated_qty: int


class CreatorBidListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bid_id: UUID
    registration_id: UUID
    bidder_type: BidderTypeEnum
    bidder_display_name: str
    company_name: Optional[str] = None
    bid_amount: float
    bid_qty: int
    allocated_qty: int
    is_winning: bool
    is_active: bool
    created_at: datetime


class CreatorAllocationSnapshotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    snapshot_id: UUID
    trigger_event: str
    trigger_bid_id: Optional[UUID] = None
    total_available_qty: int
    total_allocated_qty: int
    allocation_data: List[Dict[str, Any]]
    is_final: bool
    created_at: datetime


class CreatorAuctionResultItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    bidder_name: str
    bidder_type: str
    bid_for: Optional[str] = None
    company_name: Optional[str] = None
    gst_number: Optional[str] = None
    delivery_location: str
    requested_qty: int
    winning_qty: int
    winning_bid_amount: float
    total_payable: float
    deposit_applied: float
    balance_payable: float
    payment_status: str  # Paid, Pending, Unpaid, NA
    deposit_refund_status: str  # No refund, Forfeited, Pending, Successful
    delivery_status: str  # Pending, In Transit, Delivered, NA
    order_id: Optional[int] = None
    winner_id: Optional[UUID] = None
    is_winner: bool


class CreatorAuctionResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    auction_id: UUID
    auction_title: str
    status: AuctionStatusEnum
    total_qty: int
    total_allocated_qty: int
    unallocated_qty: int
    results: List[CreatorAuctionResultItem]

