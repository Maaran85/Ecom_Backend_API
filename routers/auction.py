from uuid import UUID
from datetime import date
from typing import List, Optional, Any
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.permissions import get_current_active_user, get_current_user_optional
from models.user import User
from models.auction import AuctionType, AuctionStatus, RegistrationStatus
from schemas.auction import (
    AuctionCreate,
    AuctionUpdate,
    AuctionCancelRequest,
    AuctionListItemResponse,
    AuctionDetailResponse,
    RegistrationOptionsResponse,
    AuctionRegistrationCreate,
    AuctionRegistrationResponse,
    AuctionRegistrationPaymentVerify,
    CreatorRegistrationListItem,
    PaymentIntentInfo,
    BidderTypeEnum,
    DepositPaymentStatusEnum,
    RegistrationStatusEnum,
    AuctionBidCreate,
    AuctionBidResponse,
    MyBidAllocationResponse,
    PublicAuctionLiveStateResponse,
    CreatorBidListItem,
    CreatorAllocationSnapshotResponse,
    CreatorAuctionResultResponse,
)
from services.auction_service import AuctionService

router = APIRouter(prefix="/auctions", tags=["Unified Auctions"])


@router.post("", response_model=AuctionDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_auction(
    data: AuctionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Creates a new unified auction in SCHEDULED status.
    Supports:
    - Type A: Partner -> Dealer (creator must be Partner or Admin)
    - Type B: Dealer -> Customer (creator must be Dealer or Admin)
    """
    auction = await AuctionService.create_auction(db=db, user=current_user, data=data)
    return await AuctionService.get_auction_detail(db=db, auction_id=auction.id, current_user=current_user)


@router.get("", response_model=List[AuctionListItemResponse])
async def list_auctions(
    my_auctions: bool = Query(False, description="Filter auctions owned by current user / organization"),
    status: Optional[AuctionStatus] = Query(None, description="Filter by status (SCHEDULED, PUBLISHED, ACTIVE, CLOSED, CANCELLED)"),
    auction_type: Optional[AuctionType] = Query(None, description="Filter by auction type"),
    product_id: Optional[UUID] = Query(None, description="Filter by product ID"),
    phase: Optional[str] = Query(None, description="Filter by phase: ALL, UPCOMING, ONGOING, CONCLUDED, WON"),
    start_date: Optional[date] = Query(None, description="Filter auctions whose scheduled_start_time >= start_date (UTC)"),
    end_date: Optional[date] = Query(None, description="Filter auctions whose scheduled_start_time <= end_date (UTC)"),
    search: Optional[str] = Query(None, description="Search by auction title, auction ID, or product name"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    Lists auctions.
    - If my_auctions=True: lists creator-specific auctions across all statuses with available actions.
    - If my_auctions=False: lists public/bidder eligible auctions (PUBLISHED, ACTIVE, CLOSED).
    """
    return await AuctionService.list_auctions(
        db=db,
        current_user=current_user,
        my_auctions=my_auctions,
        status_filter=status,
        auction_type_filter=auction_type,
        product_id_filter=product_id,
        phase_filter=phase,
        start_date=start_date,
        end_date=end_date,
        search=search,
        skip=skip,
        limit=limit,
    )


@router.get("/creator/my-auctions", response_model=List[AuctionListItemResponse])
async def list_my_auctions(
    status: Optional[AuctionStatus] = Query(None, description="Filter by status"),
    auction_type: Optional[AuctionType] = Query(None, description="Filter by auction type"),
    product_id: Optional[UUID] = Query(None, description="Filter by product ID"),
    phase: Optional[str] = Query(None, description="Filter by phase: ALL, UPCOMING, ONGOING, CONCLUDED, WON"),
    start_date: Optional[date] = Query(None, description="Filter auctions whose scheduled_start_time >= start_date (UTC)"),
    end_date: Optional[date] = Query(None, description="Filter auctions whose scheduled_start_time <= end_date (UTC)"),
    search: Optional[str] = Query(None, description="Search by auction title, auction ID, or product name"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Dedicated endpoint for creators to view their organization's auctions
    with real-time registered bidder counts and permitted action controls.
    """
    return await AuctionService.list_auctions(
        db=db,
        current_user=current_user,
        my_auctions=True,
        status_filter=status,
        auction_type_filter=auction_type,
        product_id_filter=product_id,
        phase_filter=phase,
        start_date=start_date,
        end_date=end_date,
        search=search,
        skip=skip,
        limit=limit,
    )


@router.get("/{auction_id}", response_model=AuctionDetailResponse)
async def get_auction_detail(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    Returns complete auction details including product info, pricing,
    schedules, deposit rules, and registration count.
    Never exposes internal/private bidder data.
    """
    return await AuctionService.get_auction_detail(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )


@router.put("/{auction_id}", response_model=AuctionDetailResponse)
async def edit_auction(
    auction_id: UUID,
    data: AuctionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Edits an auction.
    Only permitted for auctions in SCHEDULED status.
    Creator identity and ownership are strictly immutable.
    """
    auction = await AuctionService.edit_auction(
        db=db,
        auction_id=auction_id,
        user=current_user,
        data=data,
    )
    return await AuctionService.get_auction_detail(
        db=db,
        auction_id=auction.id,
        current_user=current_user,
    )


@router.post("/{auction_id}/publish", response_model=AuctionDetailResponse)
async def publish_auction(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Publishes a SCHEDULED auction.
    Sets status to PUBLISHED and records publication timestamp.
    Does not activate bidding prematurely.
    """
    auction = await AuctionService.publish_auction(
        db=db,
        auction_id=auction_id,
        user=current_user,
    )
    return await AuctionService.get_auction_detail(
        db=db,
        auction_id=auction.id,
        current_user=current_user,
    )


@router.post("/{auction_id}/cancel", response_model=AuctionDetailResponse)
async def cancel_auction(
    auction_id: UUID,
    cancel_req: Optional[AuctionCancelRequest] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """
    Cancels an auction in SCHEDULED or PUBLISHED status.
    ACTIVE auctions cannot be cancelled.
    Safely transitions registrations without deleting records.
    """
    reason = cancel_req.reason if cancel_req else None
    auction = await AuctionService.cancel_auction(
        db=db,
        auction_id=auction_id,
        user=current_user,
        reason=reason,
    )
    return await AuctionService.get_auction_detail(
        db=db,
        auction_id=auction.id,
        current_user=current_user,
    )


@router.post("/sync-lifecycle")
async def sync_auction_lifecycle_endpoint(
    db: AsyncSession = Depends(get_db),
):
    """
    Manually triggers lifecycle status synchronization across all
    PUBLISHED and ACTIVE auctions.
    """
    transitioned = await AuctionService.sync_all_active_auctions(db=db)
    return {"status": "ok", "transitioned_count": transitioned}


def build_registration_response(reg, payment=None) -> AuctionRegistrationResponse:
    payment_intent = None
    if payment and reg.registration_status == RegistrationStatus.PENDING:
        from decimal import Decimal, ROUND_HALF_UP
        amount_dec = Decimal(str(payment.amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        amount_paise = int((amount_dec * Decimal("100")).to_integral_value())
        payment_intent = PaymentIntentInfo(
            payment_id=payment.id,
            transaction_id=payment.transaction_id,
            amount=float(payment.amount),
            amount_paise=amount_paise,
            currency=payment.currency or "INR",
            gateway=payment.payment_gateway,
            payment_url=f"/mock-payment/{payment.id}",
            razorpay_order_id=payment.gateway_order_id or f"order_{payment.transaction_id}",
            key_id=getattr(payment, "_checkout_key_id", None) or "rzp_test_mockkey12345",
        )

    return AuctionRegistrationResponse(
        id=reg.id,
        auction_id=reg.auction_id,
        bidder_type=BidderTypeEnum(reg.bidder_type.value),
        bidder_user_id=reg.bidder_user_id,
        customer_id=reg.customer_id,
        dealer_id=reg.dealer_id,
        requested_qty=reg.requested_qty,
        bid_for=reg.bid_for.value if reg.bid_for else None,
        company_name=reg.company_name,
        gst_number=reg.gst_number,
        delivery_address_id=reg.delivery_address_id,
        delivery_hub_id=reg.delivery_hub_id,
        deposit_amount=float(reg.deposit_amount or 0.0),
        gst_amount=float(reg.gst_amount or 0.0),
        total_deposit_paid=float(reg.total_deposit_paid or 0.0),
        deposit_status=DepositPaymentStatusEnum(reg.deposit_status.value),
        registration_status=RegistrationStatusEnum(reg.registration_status.value),
        payment_id=reg.payment_id,
        created_at=reg.created_at,
        payment_intent=payment_intent,
    )


@router.get("/creator/{auction_id}/registrations", response_model=List[CreatorRegistrationListItem])
async def list_creator_registrations(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Creator-only endpoint: Lists registered bidders for an auction with
    masked customer identities and organization data isolation.
    """
    return await AuctionService.list_auction_registrations_for_creator(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )


@router.get("/creator/{auction_id}/bids", response_model=List[CreatorBidListItem])
async def list_creator_bids(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Creator-only endpoint: Lists all bids (active and outbid) submitted for an auction,
    with anonymized customer identities and full bid quantities.
    """
    return await AuctionService.list_creator_bids(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )


@router.get("/creator/{auction_id}/snapshots", response_model=List[CreatorAllocationSnapshotResponse])
async def list_creator_allocation_snapshots(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Creator-only endpoint: Lists historical allocation snapshots for auditing dynamic allotment progression.
    """
    return await AuctionService.list_creator_allocation_snapshots(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )


@router.get("/creator/{auction_id}/results", response_model=CreatorAuctionResultResponse)
async def get_creator_auction_results(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Creator-only endpoint: Returns detailed outcome summary of an auction
    including bidder names, winning quantities, bid amounts, payment status,
    deposit refund status, and delivery status.
    """
    return await AuctionService.get_creator_auction_results(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )


@router.post("/{auction_id}/close", response_model=AuctionDetailResponse)
async def close_auction_endpoint(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Closes an auction, finalizes winners, creates AuctionWinner records,
    and releases any unallocated inventory back to retail stock.
    """
    auction = await AuctionService.close_auction(
        db=db,
        auction_id=auction_id,
        for_update=True,
    )
    return await AuctionService.get_auction_detail(
        db=db,
        auction_id=auction.id,
        current_user=current_user,
    )


@router.post("/winners/{winner_id}/convert-to-order")
async def convert_winner_to_order_endpoint(
    winner_id: UUID,
    order_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Converts a winning allocation into a formal order and deducts physical inventory,
    atomically consuming the reservation with zero double-counting.
    """
    winner = await AuctionService.convert_winner_to_order(
        db=db,
        winner_id=winner_id,
        current_user=current_user,
        order_id=order_id,
    )
    return {
        "status": "converted",
        "winner_id": winner.id,
        "auction_id": winner.auction_id,
        "order_id": winner.order_id,
        "payment_status": winner.payment_status.value,
        "allocated_qty": winner.allocated_qty,
        "balance_paid": float(winner.balance_paid),
    }


@router.post("/winners/{winner_id}/mark-default")
async def mark_winner_default_endpoint(
    winner_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Marks a winning bidder as defaulted, forfeits deposit, and releases
    their reserved allocated units back to general retail stock.
    """
    winner = await AuctionService.handle_winner_default(
        db=db,
        winner_id=winner_id,
        current_user=current_user,
    )
    return {
        "status": "defaulted",
        "winner_id": winner.id,
        "auction_id": winner.auction_id,
        "payment_status": winner.payment_status.value,
        "is_defaulted": winner.is_defaulted,
        "deposit_forfeited": winner.deposit_forfeited,
        "released_qty": winner.allocated_qty,
    }


@router.post("/registrations/{registration_id}/verify-deposit", response_model=AuctionRegistrationResponse)
async def verify_registration_deposit(
    registration_id: UUID,
    payment_data: AuctionRegistrationPaymentVerify,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Payment gateway verification endpoint: confirms deposit payment,
    transitions registration to CONFIRMED, and logs audit events idempotently.
    """
    reg, payment = await AuctionService.verify_registration_deposit_payment(
        db=db,
        registration_id=registration_id,
        current_user=current_user,
        payment_data=payment_data,
    )
    return build_registration_response(reg, payment)


@router.post("/registrations/{registration_id}/pay-deposit", response_model=AuctionRegistrationResponse)
async def pay_registration_deposit(
    registration_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Retries deposit payment for an eligible pending registration.
    Generates a new Razorpay gateway order while preserving previous attempts for audit history.
    """
    reg, payment = await AuctionService.retry_registration_deposit_payment(
        db=db,
        registration_id=registration_id,
        current_user=current_user,
    )
    return build_registration_response(reg, payment)


@router.get("/{auction_id}/registration-options", response_model=RegistrationOptionsResponse)
async def get_registration_options(
    auction_id: UUID,
    requested_qty: Optional[int] = Query(None, gt=0, description="Optional quantity for dynamic deposit preview"),
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Fetches available delivery options (Hubs for Dealers, Addresses for Customers),
    eligibility status, and dynamic deposit calculation preview.
    """
    return await AuctionService.get_registration_options(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
        requested_qty=requested_qty,
    )


@router.post("/{auction_id}/register", response_model=AuctionRegistrationResponse, status_code=status.HTTP_201_CREATED)
async def register_for_auction(
    auction_id: UUID,
    data: AuctionRegistrationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Registers an eligible user (Dealer for Type A, Customer for Type B) for an auction.
    Supports deposit-disabled (instant confirmation) and deposit-enabled (payment intent).
    """
    reg, payment = await AuctionService.register_for_auction(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
        data=data,
    )
    return build_registration_response(reg, payment)


@router.get("/{auction_id}/my-registration", response_model=AuctionRegistrationResponse)
async def get_my_registration(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Returns authenticated user's registration details and payment status for this auction.
    """
    reg, payment = await AuctionService.get_my_registration(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )
    return build_registration_response(reg, payment)


@router.post("/{auction_id}/bids", response_model=AuctionBidResponse, status_code=status.HTTP_201_CREATED)
async def place_bid(
    auction_id: UUID,
    bid_data: AuctionBidCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Places a bid on an active auction with serialized row locking,
    single active bid replacement, and dynamic greedy quantity allocation.
    """
    return await AuctionService.place_bid(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
        bid_data=bid_data,
    )


@router.get("/{auction_id}/bids/my-bid", response_model=MyBidAllocationResponse)
async def get_my_bid_and_allocation(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    """
    Returns authenticated bidder's current active bid, dynamic allocation quantity,
    winning status, total payable estimate, and full bidding history.
    """
    return await AuctionService.get_my_bid_and_allocation(
        db=db,
        auction_id=auction_id,
        current_user=current_user,
    )


@router.get("/{auction_id}/live", response_model=PublicAuctionLiveStateResponse)
async def get_public_live_state(
    auction_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Optional[User] = Depends(get_current_user_optional),
):
    """
    Returns real-time aggregate auction metrics for live screen display.
    Privacy-preserving: contains NO participant identities or competitor bid records.
    """
    return await AuctionService.get_public_live_state(
        db=db,
        auction_id=auction_id,
    )


class BalancePaymentVerifyPayload(BaseModel):
    payment_id: Optional[int] = None
    gateway_order_id: Optional[str] = None
    gateway_payment_id: Optional[str] = None
    signature: Optional[str] = None
    simulate_success: Optional[bool] = None


@router.post("/winners/{winner_id}/balance-payment-intent")
async def initiate_winner_balance_payment_endpoint(
    winner_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    winner, payment = await AuctionService.initiate_winner_balance_payment(
        db=db,
        winner_id=winner_id,
        current_user=current_user,
    )
    return {
        "winner_id": str(winner.id),
        "auction_id": str(winner.auction_id),
        "taxable_amount": float(winner.taxable_amount) if winner.taxable_amount is not None else None,
        "gst_rate": float(winner.gst_rate) if winner.gst_rate is not None else None,
        "gst_amount": float(winner.gst_amount) if winner.gst_amount is not None else None,
        "total_payable": float(winner.total_payable),
        "deposit_applied": float(winner.deposit_applied),
        "balance_payable": float(winner.balance_payable),
        "payment_status": winner.payment_status.value,
        "order_id": winner.order_id,
        "payment_intent": {
            "payment_id": payment.id,
            "transaction_id": payment.transaction_id,
            "gateway_order_id": payment.gateway_order_id,
            "provider": payment.payment_gateway,
            "amount": float(payment.amount),
            "currency": payment.currency,
            "status": payment.status.value,
        } if payment else None,
    }


@router.post("/winners/{winner_id}/verify-balance-payment")
async def verify_winner_balance_payment_endpoint(
    winner_id: UUID,
    payload: BalancePaymentVerifyPayload,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    winner, payment = await AuctionService.verify_winner_balance_payment(
        db=db,
        winner_id=winner_id,
        current_user=current_user,
        payment_id=payload.payment_id,
        gateway_order_id=payload.gateway_order_id,
        gateway_payment_id=payload.gateway_payment_id,
        signature=payload.signature,
        simulate_success=payload.simulate_success,
    )
    ord_num = None
    inv_num = None
    if winner.order_id:
        from sqlalchemy import select
        from models.cart import Order as CartOrder
        from models.invoice import OrderInvoice as InvModel
        ord_obj = (await db.execute(select(CartOrder).where(CartOrder.id == winner.order_id))).scalar_one_or_none()
        if ord_obj:
            ord_num = ord_obj.order_number
            inv_num = ord_obj.tax_invoice_no
        if not inv_num:
            inv_num = (await db.execute(select(InvModel.invoice_number).where(InvModel.order_id == winner.order_id))).scalar_one_or_none()
    return {
        "message": "Balance payment verified and order created successfully",
        "winner_id": str(winner.id),
        "order_id": winner.order_id,
        "order_number": ord_num,
        "invoice_number": inv_num,
        "taxable_amount": float(winner.taxable_amount) if winner.taxable_amount is not None else None,
        "gst_rate": float(winner.gst_rate) if winner.gst_rate is not None else None,
        "gst_amount": float(winner.gst_amount) if winner.gst_amount is not None else None,
        "total_payable": float(winner.total_payable),
        "deposit_applied": float(winner.deposit_applied),
        "balance_payable": float(winner.balance_payable),
        "balance_paid": float(winner.balance_paid),
        "payment_status": winner.payment_status.value,
        "payment_id": payment.id,
        "transaction_id": payment.transaction_id,
        "verification_status": payment.verification_status,
    }


async def _load_authorized_forfeiture_receipt(
    db: AsyncSession,
    winner_id: UUID,
    current_user: Any,
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload
    from models.auction import AuctionWinner, WinnerPaymentStatus
    from models.user import UserRole

    w_res = await db.execute(
        select(AuctionWinner)
        .options(selectinload(AuctionWinner.auction), selectinload(AuctionWinner.registration))
        .where(AuctionWinner.id == winner_id)
    )
    winner = w_res.scalar_one_or_none()
    if not winner:
        raise HTTPException(status_code=404, detail="Auction winner record not found")

    # Allow owning winner, Admin/Super Admin, or owning Type B Dealer
    user_role = getattr(current_user, "role", None)
    is_admin = user_role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    is_seller_dealer = False
    if not is_admin and winner.auction and winner.auction.dealer_id and user_role == UserRole.DEALER:
        dealer_obj = await AuctionService.get_dealer_for_user(current_user, db)
        if dealer_obj and dealer_obj.id == winner.auction.dealer_id:
            is_seller_dealer = True
    if not is_admin and not is_seller_dealer:
        await AuctionService._authorize_winner_caller(db, winner, current_user)

    if not winner.is_defaulted or not winner.deposit_forfeited or winner.payment_status != WinnerPaymentStatus.DEFAULTED:
        raise HTTPException(
            status_code=400,
            detail="Deposit forfeiture receipt is only available after the winner is officially defaulted and the deposit is forfeited.",
        )

    receipt = await AuctionService.ensure_forfeiture_receipt(db, winner)
    if not receipt:
        raise HTTPException(
            status_code=400,
            detail="No forfeited deposit found for this winner.",
        )
    await db.commit()
    await db.refresh(receipt)
    return receipt


@router.get("/winners/{winner_id}/forfeiture-receipt")
async def get_winner_forfeiture_receipt_endpoint(
    winner_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    receipt = await _load_authorized_forfeiture_receipt(db, winner_id, current_user)
    return {
        "id": str(receipt.id),
        "receipt_number": receipt.receipt_number,
        "winner_id": str(receipt.winner_id),
        "auction_id": str(receipt.auction_id),
        "auction_title": receipt.auction_title,
        "winner_name": receipt.winner_name,
        "winner_identifier": receipt.winner_identifier,
        "deposit_payment_id": receipt.deposit_payment_id,
        "deposit_transaction_id": receipt.deposit_transaction_id,
        "deposit_payment_date": receipt.deposit_payment_date.isoformat() if receipt.deposit_payment_date else None,
        "deposit_amount_received": float(receipt.deposit_amount_received),
        "outstanding_balance_unpaid": float(receipt.outstanding_balance_unpaid),
        "balance_payment_deadline": receipt.balance_payment_deadline.isoformat() if receipt.balance_payment_deadline else None,
        "defaulted_at": receipt.defaulted_at.isoformat() if receipt.defaulted_at else None,
        "forfeited_amount": float(receipt.forfeited_amount),
        "forfeiture_status": receipt.forfeiture_status,
        "created_at": receipt.created_at.isoformat() if receipt.created_at else None,
    }


@router.get("/winners/{winner_id}/forfeiture-receipt/pdf")
async def download_winner_forfeiture_receipt_pdf_endpoint(
    winner_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    from fastapi.responses import Response
    from services.invoice_pdf import generate_forfeiture_receipt_pdf

    receipt = await _load_authorized_forfeiture_receipt(db, winner_id, current_user)
    pdf_buffer = generate_forfeiture_receipt_pdf(receipt)
    filename = f"Forfeiture_Receipt_{receipt.receipt_number}.pdf"
    return Response(
        content=pdf_buffer.getvalue(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


def _serialize_type_a_order(order: Any, auction_obj: Any = None) -> dict:
    item = order.items[0] if order.items else None
    shipment = order.shipments[0] if getattr(order, "shipments", None) else None
    invoice = order.invoices[0] if getattr(order, "invoices", None) else None
    cust = getattr(order, "customer", None)
    addr = getattr(order, "shipping_address", None)
    addr_str = None
    if addr:
        addr_str = ", ".join(filter(None, [
            getattr(addr, "address_line1", None),
            getattr(addr, "address_line2", None),
            getattr(addr, "city", None),
            getattr(addr, "state", None),
            getattr(addr, "pincode", None),
        ]))
    return {
        "id": order.id,
        "order_number": order.order_number,
        "auction_id": str(order.auction_id) if order.auction_id else None,
        "auction_title": auction_obj.title if auction_obj else None,
        "auction_type": (auction_obj.auction_type.value if hasattr(auction_obj.auction_type, "value") else str(auction_obj.auction_type)) if auction_obj else ("PARTNER_TO_DEALER" if order.buyer_dealer_id else "DEALER_TO_CUSTOMER"),
        "auction_winner_id": str(order.auction_winner_id) if order.auction_winner_id else None,
        "partner_id": order.partner_id,
        "partner_name": order.partner.partner_name if getattr(order, "partner", None) else None,
        "buyer_dealer_id": str(order.buyer_dealer_id) if order.buyer_dealer_id else None,
        "dealer_name": order.buyer_dealer.business_name if getattr(order, "buyer_dealer", None) else None,
        "customer_id": order.customer_id,
        "customer_name": getattr(cust, "full_name", None) or getattr(cust, "email", None) if cust else None,
        "shipping_address": addr_str,
        "delivery_hub_id": order.delivery_hub_id,
        "delivery_hub_name": order.delivery_hub.name if getattr(order, "delivery_hub", None) else None,
        "product_id": str(item.product_id) if item else None,
        "product_name": item.product.name if (item and item.product) else None,
        "quantity": item.quantity if item else 0,
        "unit_price": float(item.price) if item else 0.0,
        "subtotal": float(order.subtotal),
        "deposit_applied": float(order.deposit_applied or 0.0),
        "total_amount": float(order.total_amount),
        "tax_amount": float(order.tax_amount or 0.0),
        "cgst_amount": float(order.cgst_amount or 0.0),
        "sgst_amount": float(order.sgst_amount or 0.0),
        "igst_amount": float(order.igst_amount or 0.0),
        "status": order.status.value if hasattr(order.status, "value") else str(order.status),
        "payment_method": order.payment_method,
        "tax_invoice_no": invoice.invoice_number if invoice else order.tax_invoice_no,
        "created_at": order.created_at,
        "delivered_at": order.delivered_at,
        "shipment": {
            "id": str(shipment.id),
            "shipment_status": shipment.shipment_status,
            "delivery_method": getattr(shipment, "delivery_method", "COURIER"),
            "courier_provider": shipment.courier_provider,
            "courier_name": shipment.courier_name,
            "awb_number": shipment.awb_number,
            "tracking_url": shipment.tracking_url,
            "weight_kg": shipment.weight_kg,
            "dimensions": shipment.dimensions,
            "package_notes": shipment.package_notes,
            "dispatched_at": shipment.dispatched_at,
            "dispatched_by": getattr(shipment, "dispatched_by", None),
            "estimated_delivery": shipment.estimated_delivery,
            "delivered_at": shipment.delivered_at,
            "receipt_confirmed_at": shipment.receipt_confirmed_at,
            "received_qty": shipment.received_qty,
            "tracking_events": [
                {
                    "id": str(ev.id),
                    "status": ev.status,
                    "event_location": ev.event_location,
                    "remarks": ev.remarks,
                    "event_source": ev.event_source,
                    "event_timestamp": ev.event_timestamp,
                }
                for ev in (shipment.tracking_events or [])
            ],
        } if shipment else None,
    }


@router.get("/orders/partner")
async def list_partner_type_a_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload, joinedload
    from models.cart import Order, OrderItem
    from models.shipment import Shipment
    from models.user import UserRole

    is_admin = current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]
    is_partner = current_user.partner_id is not None or str(current_user.role.value).startswith("partner")
    if not is_admin and not is_partner:
        raise HTTPException(status_code=403, detail="Only partner or admin users can view Type A partner orders")

    q = (
        select(Order)
        .options(
            selectinload(Order.items).joinedload(OrderItem.product),
            selectinload(Order.shipments).selectinload(Shipment.tracking_events),
            selectinload(Order.invoices),
            joinedload(Order.buyer_dealer),
            joinedload(Order.partner),
            joinedload(Order.delivery_hub),
        )
        .where(Order.is_auction_order == True, Order.buyer_dealer_id.isnot(None))
        .order_by(Order.created_at.desc())
    )
    if not is_admin and current_user.partner_id:
        q = q.where(Order.partner_id == current_user.partner_id)

    res = await db.execute(q)
    orders = res.scalars().all()
    if status_filter:
        sf = status_filter.strip().lower()
        def _matches_status(o: Any) -> bool:
            ord_st = (o.status.value if hasattr(o.status, "value") else str(o.status)).lower()
            ship = o.shipments[0] if getattr(o, "shipments", None) else None
            ship_st = (ship.shipment_status or "").lower() if ship else ""
            return ord_st == sf or ship_st == sf
        orders = [o for o in orders if _matches_status(o)]
    return [_serialize_type_a_order(o) for o in orders]


@router.get("/orders/dealer-b2b")
async def list_dealer_type_a_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    paginated: bool = Query(False),
    page: int = Query(1, ge=1),
    limit: int = Query(10, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload, joinedload
    from models.cart import Order, OrderItem
    from models.shipment import Shipment
    from models.auction import Auction, AuctionType

    dealer = await AuctionService.get_dealer_for_user(current_user, db)
    if not dealer:
        raise HTTPException(status_code=403, detail="Dealer profile not found")

    q = (
        select(Order, Auction)
        .join(Auction, Auction.id == Order.auction_id)
        .options(
            selectinload(Order.items).joinedload(OrderItem.product),
            selectinload(Order.shipments).selectinload(Shipment.tracking_events),
            selectinload(Order.invoices),
            joinedload(Order.buyer_dealer),
            joinedload(Order.partner),
            joinedload(Order.delivery_hub),
        )
        .where(
            Order.is_auction_order == True,
            Order.buyer_dealer_id == dealer.id,
            Auction.auction_type == AuctionType.PARTNER_TO_DEALER,
        )
        .order_by(Order.created_at.desc())
    )
    res = await db.execute(q)
    rows = res.unique().all()

    def _is_dispatched(ship: Any) -> bool:
        if not ship:
            return False
        st_u = (ship.shipment_status or "").upper()
        return bool(ship.dispatched_at is not None or st_u in ("IN_TRANSIT", "DELIVERED", "RECEIPT_CONFIRMED"))

    def _is_receipt_confirmed(o: Any, ship: Any) -> bool:
        ord_st = (o.status.value if hasattr(o.status, "value") else str(o.status)).upper()
        ship_st = (ship.shipment_status or "").upper() if ship else ""
        return bool((ship and ship.receipt_confirmed_at is not None) or ship_st == "RECEIPT_CONFIRMED" or ord_st == "COMPLETED")

    def _is_awaiting_receipt(o: Any, ship: Any) -> bool:
        return _is_dispatched(ship) and not _is_receipt_confirmed(o, ship)

    counts = {
        "total": len(rows),
        "awaiting_dispatch": sum(
            1 for o, _a in rows
            if not _is_dispatched(o.shipments[0] if getattr(o, "shipments", None) else None)
            and not _is_receipt_confirmed(o, o.shipments[0] if getattr(o, "shipments", None) else None)
        ),
        "awaiting_receipt": sum(
            1 for o, _a in rows
            if _is_awaiting_receipt(o, o.shipments[0] if getattr(o, "shipments", None) else None)
        ),
        "receipt_confirmed": sum(
            1 for o, _a in rows
            if _is_receipt_confirmed(o, o.shipments[0] if getattr(o, "shipments", None) else None)
        ),
    }

    if status_filter and status_filter.strip().lower() != "all":
        sf = status_filter.strip().lower()
        def _matches_status(o: Any) -> bool:
            ord_st = (o.status.value if hasattr(o.status, "value") else str(o.status)).lower()
            ship = o.shipments[0] if getattr(o, "shipments", None) else None
            ship_st = (ship.shipment_status or "").lower() if ship else ""
            if sf == "awaiting_receipt":
                return _is_awaiting_receipt(o, ship)
            if sf == "awaiting_dispatch":
                return not _is_dispatched(ship) and not _is_receipt_confirmed(o, ship)
            if sf in ("receipt_confirmed", "processed"):
                return _is_receipt_confirmed(o, ship)
            return ord_st == sf or ship_st == sf
        rows = [(o, a) for o, a in rows if _matches_status(o)]

    if search and search.strip():
        sq = search.strip().lower()
        def _matches_search(o: Any, a: Any) -> bool:
            item = o.items[0] if getattr(o, "items", None) else None
            prod_name = (item.product.name or "") if (item and getattr(item, "product", None)) else ""
            ship = o.shipments[0] if getattr(o, "shipments", None) else None
            awb = (ship.awb_number or "") if ship else ""
            courier = (ship.courier_name or "") if ship else ""
            partner_name = (o.partner.partner_name or "") if getattr(o, "partner", None) else ""
            return (
                sq in (o.order_number or "").lower()
                or sq in str(o.auction_id or "").lower()
                or sq in (a.title or "").lower()
                or sq in prod_name.lower()
                or sq in partner_name.lower()
                or sq in awb.lower()
                or sq in courier.lower()
            )
        rows = [(o, a) for o, a in rows if _matches_search(o, a)]

    serialized = [_serialize_type_a_order(o, a) for o, a in rows]
    if not paginated:
        return serialized

    total = len(serialized)
    total_pages = max(1, (total + limit - 1) // limit)
    offset = (page - 1) * limit
    return {
        "items": serialized[offset : offset + limit],
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "counts": counts,
    }


@router.get("/orders/dealer-type-b")
async def list_dealer_type_b_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload, joinedload
    from models.cart import Order, OrderItem
    from models.shipment import Shipment
    from models.auction import Auction, AuctionType

    dealer = await AuctionService.get_dealer_for_user(current_user, db)
    if not dealer:
        raise HTTPException(status_code=403, detail="Dealer profile not found")

    q = (
        select(Order)
        .join(Auction, Auction.id == Order.auction_id)
        .options(
            selectinload(Order.items).joinedload(OrderItem.product),
            selectinload(Order.shipments).selectinload(Shipment.tracking_events),
            selectinload(Order.invoices),
            joinedload(Order.customer),
            joinedload(Order.shipping_address),
        )
        .where(
            Order.is_auction_order == True,
            Auction.auction_type == AuctionType.DEALER_TO_CUSTOMER,
            Auction.dealer_id == dealer.id,
        )
        .order_by(Order.created_at.desc())
    )
    res = await db.execute(q)
    orders = res.scalars().unique().all()
    if status_filter:
        orders = [o for o in orders if (o.status.value if hasattr(o.status, "value") else str(o.status)).lower() == status_filter.lower()]
    return [_serialize_type_a_order(o) for o in orders]


@router.get("/orders/{order_id}")
async def get_type_a_order_detail(
    order_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: Any = Depends(get_current_active_user),
):
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload, joinedload
    from models.cart import Order, OrderItem
    from models.shipment import Shipment
    from models.user import UserRole
    from models.auction import Auction

    q = (
        select(Order)
        .options(
            selectinload(Order.items).joinedload(OrderItem.product),
            selectinload(Order.shipments).selectinload(Shipment.tracking_events),
            selectinload(Order.invoices),
            joinedload(Order.buyer_dealer),
            joinedload(Order.partner),
            joinedload(Order.delivery_hub),
            joinedload(Order.customer),
            joinedload(Order.shipping_address),
        )
        .where(Order.id == order_id)
    )
    res = await db.execute(q)
    order = res.scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    auction_obj = None
    if order.auction_id:
        auc_res = await db.execute(select(Auction).where(Auction.id == order.auction_id))
        auction_obj = auc_res.scalar_one_or_none()

    is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
    authorized = False
    if is_customer:
        authorized = (order.customer_id == current_user.id)
    elif current_user.role in [UserRole.ADMIN, UserRole.SUPER_ADMIN]:
        authorized = True
    elif order.partner_id and current_user.partner_id == order.partner_id:
        authorized = True
    else:
        dealer = await AuctionService.get_dealer_for_user(current_user, db)
        if dealer and order.buyer_dealer_id == dealer.id:
            authorized = True
        elif dealer and auction_obj and auction_obj.dealer_id == dealer.id:
            authorized = True
    if not authorized:
        raise HTTPException(status_code=403, detail="Not authorized to view this order")
    return _serialize_type_a_order(order, auction_obj=auction_obj)


