import uuid
from uuid import UUID
from datetime import datetime, date, time, timezone, timedelta
from typing import Optional, List, Dict, Any, Tuple
import logging
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_, update, cast, String
from sqlalchemy.orm import selectinload, joinedload
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException, status
from services.razorpay_service import RazorpayService

from models.auction import (
    Auction,
    AuctionType,
    AuctionStatus,
    UnifiedAuctionRegistration,
    RegistrationStatus,
    BidderType,
    BidForType,
    DepositPaymentStatus,
    UnifiedAuctionBid,
    AuctionAllocationSnapshot,
    BidStatus,
    AuctionWinner,
    WinnerPaymentStatus,
    AuctionForfeitureReceipt,
)
from models.user import User, UserRole
from models.customer_user import CustomerUser
from models.dealer import Dealer
from models.partner import Partner
from models.product import Product
from models.hub import DeliveryHub
from models.address import Address
from models.location import State
from models.payment import Payment, PaymentMethod, PaymentStatus, PaymentWebhook
from models.inventory import ProductInventory, StockMovement, MovementType
from models.cart import Order, OrderItem, OrderStatus
from models.invoice import OrderInvoice
from models.notification import NotificationType
from services.payment_provider import get_payment_provider
from services.shipment_service import ShipmentService
from services.notification import AppNotificationService
from schemas.auction import (
    AuctionCreate,
    AuctionUpdate,
    AuctionListItemResponse,
    AuctionDetailResponse,
    DepositCalculationResponse,
    AuctionTypeEnum,
    AuctionStatusEnum,
    BidderTypeEnum,
    BidForTypeEnum,
    DepositPaymentStatusEnum,
    RegistrationStatusEnum,
    RegistrationHubOption,
    RegistrationAddressOption,
    RegistrationOptionsResponse,
    AuctionRegistrationCreate,
    AuctionRegistrationResponse,
    AuctionRegistrationPaymentVerify,
    CreatorRegistrationListItem,
    PaymentIntentInfo,
    AuctionBidCreate,
    AuctionBidResponse,
    MyBidAllocationResponse,
    PublicAuctionLiveStateResponse,
    CreatorBidListItem,
    CreatorAllocationSnapshotResponse,
    CreatorAuctionResultItem,
    CreatorAuctionResultResponse,
)
from core.permissions import DEALER_ROLES

logger = logging.getLogger(__name__)


def ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Ensure datetime is timezone-aware in UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class AuctionService:

    @staticmethod
    async def get_dealer_for_user(user: User, db: AsyncSession) -> Optional[Dealer]:
        """Resolves the active Dealer record for a given User."""
        if not user or not hasattr(user, "role") or getattr(user, "is_customer", False):
            return None

        # 1. Primary dealer user
        res = await db.execute(
            select(Dealer).where(Dealer.is_deleted == False, Dealer.user_id == user.id)
        )
        dealer = res.scalar_one_or_none()
        if dealer:
            return dealer
        
        # 2. Staff user associated with dealer_id
        if getattr(user, "dealer_id", None):
            res = await db.execute(
                select(Dealer).where(Dealer.is_deleted == False, Dealer.id == user.dealer_id)
            )
            dealer = res.scalar_one_or_none()
            if dealer:
                return dealer

        return None

    @classmethod
    async def validate_creator_authorization(
        cls,
        user: User,
        auction_type: AuctionType,
        requested_partner_id: Optional[int],
        requested_dealer_id: Optional[UUID],
        db: AsyncSession,
    ) -> Tuple[str, Optional[int], Optional[UUID]]:
        """
        Validates creator role and enforces tenant-level identity isolation.
        Returns: (creator_role, partner_id, dealer_id)
        """
        if not user or not hasattr(user, "role") or getattr(user, "is_customer", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Customer users are not permitted to create auctions",
            )

        is_admin = user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

        is_dealer_role = user.role in DEALER_ROLES or user.dealer_id is not None

        if auction_type == AuctionType.PARTNER_TO_DEALER:
            # Must be Admin (Partner) or Partner staff. Dealers and Super Admin are prohibited.
            if is_dealer_role:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Dealers cannot create Partner to Dealer (Type A) auctions. Only Admin (Partner) can create Type A auctions.",
                )
            if user.role == UserRole.SUPER_ADMIN:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Super Admin cannot create or own Type A auctions. Only Admin (Partner) can create Type A auctions.",
                )

            is_admin_partner = user.role in [UserRole.ADMIN, UserRole.ADMIN_USER]
            is_partner_role = (
                user.partner_id is not None
                or str(user.role.value).startswith("partner")
            )
            if not is_admin_partner and not is_partner_role:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only Admin (Partner) or authorized partner users can create Partner to Dealer auctions",
                )

            if is_admin_partner and not user.partner_id:
                from core.platform_resolver import resolve_admin_partner_id
                partner_id = await resolve_admin_partner_id(db, user)
            elif not user.partner_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="User is not associated with an active partner organization",
                )
            else:
                partner_id = user.partner_id

            if requested_partner_id and requested_partner_id != partner_id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Partners cannot create auctions under another partner's identity",
                )
            creator_role = "PARTNER"

            # Verify partner exists and is active
            if partner_id:
                p_res = await db.execute(
                    select(Partner).where(Partner.id == partner_id, Partner.is_active == True)
                )
                if not p_res.scalar_one_or_none():
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Designated partner organization is inactive or not found",
                    )

            return creator_role, partner_id, None

        elif auction_type == AuctionType.DEALER_TO_CUSTOMER:
            # Strictly Dealer only. Admins cannot create Type B auctions even with dealer_id.
            if is_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Platform administrators cannot create Dealer to Customer (Type B) auctions. Type B auctions must be created by approved Dealers through Dealer login.",
                )

            if not is_dealer_role:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only approved dealers can create Dealer to Customer auctions",
                )

            dealer = await cls.get_dealer_for_user(user, db)
            if not dealer:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Active dealer profile not found for current user",
                )
            if not dealer.is_active:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Dealer account is inactive",
                )
            if not dealer.is_approved:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Dealer profile is pending approval. Auctions cannot be created.",
                )
            if requested_dealer_id and requested_dealer_id != dealer.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Dealers cannot create auctions under another dealer's identity",
                )
            dealer_id = dealer.id
            partner_id = dealer.partner_id
            creator_role = "DEALER"

            return creator_role, partner_id, dealer_id

        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported auction type: {auction_type}",
            )

    @classmethod
    async def get_committed_auction_stock(
        cls,
        db: AsyncSession,
        product_id: UUID,
        hub_id: Optional[int] = None,
        exclude_auction_id: Optional[UUID] = None,
    ) -> int:
        """
        Calculates total stock committed to:
        1. PUBLISHED and ACTIVE auctions (full total_qty ring-fenced).
        2. CLOSED auctions with pending winner settlement (winning allocated_qty ring-fenced
           until converted to an order or defaulted).
        """
        # 1. PUBLISHED and ACTIVE auctions
        filters_active = [
            Auction.product_id == product_id,
            Auction.status.in_([AuctionStatus.PUBLISHED, AuctionStatus.ACTIVE]),
        ]
        if hub_id is not None:
            filters_active.append(or_(Auction.hub_id == hub_id, Auction.hub_id.is_(None)))
        if exclude_auction_id is not None:
            filters_active.append(Auction.id != exclude_auction_id)

        res_active = await db.execute(
            select(func.coalesce(func.sum(Auction.total_qty), 0)).where(*filters_active)
        )
        active_committed = int(res_active.scalar() or 0)

        # 2. CLOSED auctions with pending winner allocations (from AuctionWinner table)
        filters_winners = [
            Auction.product_id == product_id,
            Auction.status == AuctionStatus.CLOSED,
            AuctionWinner.order_id.is_(None),
            AuctionWinner.is_defaulted == False,
            AuctionWinner.payment_status.in_([
                WinnerPaymentStatus.PENDING,
                WinnerPaymentStatus.PARTIALLY_PAID,
                WinnerPaymentStatus.PAID,
            ]),
        ]
        if hub_id is not None:
            filters_winners.append(or_(Auction.hub_id == hub_id, Auction.hub_id.is_(None)))
        if exclude_auction_id is not None:
            filters_winners.append(Auction.id != exclude_auction_id)

        res_winners = await db.execute(
            select(func.coalesce(func.sum(AuctionWinner.allocated_qty), 0))
            .select_from(Auction)
            .join(AuctionWinner, AuctionWinner.auction_id == Auction.id)
            .where(*filters_winners)
        )
        winner_committed = int(res_winners.scalar() or 0)

        # 3. Fallback: CLOSED auctions where AuctionWinner records have not yet been generated
        # but winning bids exist (order_id IS NULL)
        filters_fallback = [
            Auction.product_id == product_id,
            Auction.status == AuctionStatus.CLOSED,
            UnifiedAuctionBid.is_active == True,
            UnifiedAuctionBid.is_winning == True,
            UnifiedAuctionBid.allocated_qty > 0,
            UnifiedAuctionBid.order_id.is_(None),
            ~Auction.id.in_(
                select(AuctionWinner.auction_id).where(AuctionWinner.auction_id == Auction.id)
            ),
        ]
        if hub_id is not None:
            filters_fallback.append(or_(Auction.hub_id == hub_id, Auction.hub_id.is_(None)))
        if exclude_auction_id is not None:
            filters_fallback.append(Auction.id != exclude_auction_id)

        res_fallback = await db.execute(
            select(func.coalesce(func.sum(UnifiedAuctionBid.allocated_qty), 0))
            .select_from(Auction)
            .join(UnifiedAuctionBid, UnifiedAuctionBid.auction_id == Auction.id)
            .where(*filters_fallback)
        )
        fallback_committed = int(res_fallback.scalar() or 0)

        return active_committed + winner_committed + fallback_committed

    @classmethod
    async def get_committed_auction_stock_batch(
        cls,
        db: AsyncSession,
        product_ids: List[UUID],
    ) -> Dict[UUID, int]:
        """
        Calculates total stock committed to PUBLISHED/ACTIVE auctions + CLOSED auctions with pending winner settlement.
        """
        if not product_ids:
            return {}

        committed: Dict[UUID, int] = {p_id: 0 for p_id in product_ids}

        # 1. PUBLISHED and ACTIVE
        res_active = await db.execute(
            select(
                Auction.product_id,
                func.coalesce(func.sum(Auction.total_qty), 0),
            )
            .where(
                Auction.product_id.in_(product_ids),
                Auction.status.in_([AuctionStatus.PUBLISHED, AuctionStatus.ACTIVE]),
            )
            .group_by(Auction.product_id)
        )
        for row in res_active.all():
            committed[row[0]] = committed.get(row[0], 0) + int(row[1])

        # 2. CLOSED with pending winners
        res_winners = await db.execute(
            select(
                Auction.product_id,
                func.coalesce(func.sum(AuctionWinner.allocated_qty), 0),
            )
            .select_from(Auction)
            .join(AuctionWinner, AuctionWinner.auction_id == Auction.id)
            .where(
                Auction.product_id.in_(product_ids),
                Auction.status == AuctionStatus.CLOSED,
                AuctionWinner.order_id.is_(None),
                AuctionWinner.is_defaulted == False,
                AuctionWinner.payment_status.in_([
                    WinnerPaymentStatus.PENDING,
                    WinnerPaymentStatus.PARTIALLY_PAID,
                    WinnerPaymentStatus.PAID,
                ]),
            )
            .group_by(Auction.product_id)
        )
        for row in res_winners.all():
            committed[row[0]] = committed.get(row[0], 0) + int(row[1])

        # 3. Fallback for CLOSED without AuctionWinner
        res_fallback = await db.execute(
            select(
                Auction.product_id,
                func.coalesce(func.sum(UnifiedAuctionBid.allocated_qty), 0),
            )
            .select_from(Auction)
            .join(UnifiedAuctionBid, UnifiedAuctionBid.auction_id == Auction.id)
            .where(
                Auction.product_id.in_(product_ids),
                Auction.status == AuctionStatus.CLOSED,
                UnifiedAuctionBid.is_active == True,
                UnifiedAuctionBid.is_winning == True,
                UnifiedAuctionBid.allocated_qty > 0,
                UnifiedAuctionBid.order_id.is_(None),
                ~Auction.id.in_(
                    select(AuctionWinner.auction_id).where(AuctionWinner.auction_id == Auction.id)
                ),
            )
            .group_by(Auction.product_id)
        )
        for row in res_fallback.all():
            committed[row[0]] = committed.get(row[0], 0) + int(row[1])

        return committed

    @classmethod
    async def get_available_uncommitted_inventory(
        cls,
        db: AsyncSession,
        product_id: UUID,
        hub_id: Optional[int] = None,
        exclude_auction_id: Optional[UUID] = None,
        for_update: bool = False,
    ) -> Tuple[int, int, int]:
        """
        Returns (physical_stock, committed_auction_stock, available_uncommitted_stock).
        When for_update=True, acquires row-level locks on ProductInventory records.
        """
        if hub_id is not None:
            inv_query = select(ProductInventory).where(
                ProductInventory.product_id == product_id,
                ProductInventory.hub_id == hub_id,
            )
        else:
            inv_query = select(ProductInventory).where(
                ProductInventory.product_id == product_id
            )
        if for_update:
            inv_query = inv_query.with_for_update()

        inv_res = await db.execute(inv_query)
        inventories = inv_res.scalars().all()
        physical_stock = sum(inv.stock for inv in inventories)

        committed_stock = await cls.get_committed_auction_stock(
            db=db,
            product_id=product_id,
            hub_id=hub_id,
            exclude_auction_id=exclude_auction_id,
        )

        available_stock = max(0, physical_stock - committed_stock)
        return physical_stock, committed_stock, available_stock

    @classmethod
    async def validate_product_and_inventory(
        cls,
        db: AsyncSession,
        product_id: UUID,
        total_qty: int,
        creator_role: str,
        dealer_id: Optional[UUID] = None,
        hub_id: Optional[int] = None,
        exclude_auction_id: Optional[UUID] = None,
        partner_id: Optional[int] = None,
    ) -> Product:
        """Validates product existence, active/approval status, ownership, and uncommitted stock availability."""
        # 1. Product existence & status
        p_res = await db.execute(
            select(Product).where(Product.id == product_id, Product.is_deleted == False)
        )
        product = p_res.scalar_one_or_none()
        if not product:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Product not found or has been deleted",
            )
        if not product.is_approved:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Product is not approved for catalog or auction sale",
            )

        # 2. Ownership & Inventory Authorization
        # For Dealer auctions: Product must belong to that dealer (product.dealer_id == dealer_id) OR
        # be a platform/partner product (product.partner_id IS NOT NULL) where the dealer holds stock at their verified hub.
        if creator_role == "DEALER":
            is_dealer_owned = (product.dealer_id is not None and product.dealer_id == dealer_id)
            is_partner_product = (product.partner_id is not None)
            if not is_dealer_owned and not is_partner_product:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Product does not belong to this dealer",
                )
            if is_partner_product and not is_dealer_owned and not hub_id:
                # Look up if dealer has an active hub with inventory of this partner product
                d_hub_stock = await db.execute(
                    select(DeliveryHub.id)
                    .join(ProductInventory, ProductInventory.hub_id == DeliveryHub.id)
                    .where(
                        DeliveryHub.dealer_id == dealer_id,
                        DeliveryHub.is_active == True,
                        ProductInventory.product_id == product_id,
                        ProductInventory.stock > 0,
                    )
                    .order_by(DeliveryHub.is_primary.desc())
                )
                hub_id = d_hub_stock.scalars().first()
                if not hub_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Insufficient inventory: Dealer has no available stock for this partner product in any authorized warehouse",
                    )
        elif creator_role == "PARTNER":
            if not partner_id or product.partner_id != partner_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Product does not belong to this partner",
                )

        # 3. Hub validation if specified
        if hub_id is not None:
            h_res = await db.execute(
                select(DeliveryHub).where(DeliveryHub.id == hub_id, DeliveryHub.is_active == True)
            )
            hub = h_res.scalar_one_or_none()
            if not hub:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Delivery hub #{hub_id} not found or inactive",
                )
            if creator_role == "DEALER":
                if not dealer_id or hub.dealer_id != dealer_id or hub.partner_id is not None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Delivery hub does not belong to your dealership",
                    )
            elif creator_role == "PARTNER":
                if not partner_id or hub.partner_id != partner_id or hub.dealer_id is not None:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Delivery hub does not belong to your partner organization",
                    )

        # 4. Inventory check: uncommitted stock (physical minus active/published auction commitments) must cover total_qty
        physical_stock, committed_stock, available_stock = await cls.get_available_uncommitted_inventory(
            db=db,
            product_id=product_id,
            hub_id=hub_id,
            exclude_auction_id=exclude_auction_id,
            for_update=False,
        )

        if available_stock < total_qty:
            location_str = f"at hub #{hub_id}" if hub_id else "across hubs"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Insufficient inventory for auction quantity {location_str}. Available stock: {available_stock} (Physical: {physical_stock}, Committed to other auctions: {committed_stock}), requested total quantity: {total_qty}",
            )

        return product

    @classmethod
    def validate_timing_and_pricing(
        cls,
        total_qty: int,
        min_bid_qty: int,
        mrp_per_unit: float,
        min_bid_price: float,
        bid_increment: float,
        deposit_enabled: bool,
        deposit_amount: float,
        balance_payment_period_days: int,
        scheduled_start_time: datetime,
        scheduled_end_time: datetime,
        is_create: bool = True,
    ):
        """Validates all quantity, pricing, deposit, and scheduling constraints."""
        start_utc = ensure_utc(scheduled_start_time)
        end_utc = ensure_utc(scheduled_end_time)

        if min_bid_qty > total_qty:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Minimum order quantity cannot exceed total auction quantity",
            )
        if min_bid_price > mrp_per_unit:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Minimum bid price cannot exceed MRP per unit",
            )
        if bid_increment <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bid increment price must be greater than zero",
            )
        if deposit_enabled and deposit_amount <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Deposit amount must be greater than zero when deposit is enabled",
            )
        if balance_payment_period_days <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Balance payment period must be greater than zero days",
            )
        if start_utc >= end_utc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Scheduled start time must be before scheduled end time",
            )

        if is_create:
            now_utc = datetime.now(timezone.utc)
            # Allow 5 minutes clock skew leeway
            if start_utc < (now_utc - timedelta(minutes=5)):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Scheduled start time cannot be in the past",
                )

    @staticmethod
    def sync_auction_lifecycle(auction: Auction, now: Optional[datetime] = None) -> bool:
        """
        Transitions auction statuses strictly based on timestamps and rules:
        - SCHEDULED -> PUBLISHED is done explicitly via publish API.
        - PUBLISHED -> ACTIVE when now >= scheduled_start_time and now < scheduled_end_time.
        - ACTIVE/PUBLISHED -> CLOSED when now >= scheduled_end_time.
        - SCHEDULED auctions do NOT automatically become ACTIVE without being published first.
        Returns True if status changed.
        """
        if now is None:
            now = datetime.now(timezone.utc)
        now_utc = ensure_utc(now)
        start_utc = ensure_utc(auction.scheduled_start_time)
        end_utc = ensure_utc(auction.scheduled_end_time)

        changed = False

        if auction.status == AuctionStatus.PUBLISHED:
            if now_utc >= end_utc:
                auction.status = AuctionStatus.CLOSED
                auction.closed_at = auction.closed_at or now_utc
                changed = True
            elif now_utc >= start_utc:
                auction.status = AuctionStatus.ACTIVE
                changed = True

        elif auction.status == AuctionStatus.ACTIVE:
            if now_utc >= end_utc:
                auction.status = AuctionStatus.CLOSED
                auction.closed_at = auction.closed_at or now_utc
                changed = True

        return changed

    @classmethod
    def get_available_actions(
        cls,
        auction: Auction,
        user: Optional[User],
        dealer: Optional[Dealer] = None,
    ) -> List[str]:
        """Calculates allowed action buttons for the querying user."""
        if not user or not hasattr(user, "role") or getattr(user, "is_customer", False):
            return []

        is_admin = user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        is_creator = False

        if is_admin:
            # Admin exclusively manages Type A auctions
            is_creator = (auction.auction_type == AuctionType.PARTNER_TO_DEALER)
        elif auction.creator_role == "PARTNER" and user.partner_id and auction.partner_id == user.partner_id:
            is_creator = (auction.auction_type == AuctionType.PARTNER_TO_DEALER)
        elif auction.creator_role == "DEALER" and dealer and auction.dealer_id == dealer.id:
            is_creator = (auction.auction_type == AuctionType.DEALER_TO_CUSTOMER)
        elif auction.creator_id == user.id:
            if dealer and auction.auction_type == AuctionType.DEALER_TO_CUSTOMER:
                is_creator = True
            elif not dealer and auction.auction_type == AuctionType.PARTNER_TO_DEALER:
                is_creator = True

        if is_creator:
            if auction.status == AuctionStatus.SCHEDULED:
                return ["EDIT", "PUBLISH", "CANCEL"]
            elif auction.status == AuctionStatus.PUBLISHED:
                return ["CANCEL"]
            elif auction.status in (AuctionStatus.ACTIVE, AuctionStatus.CLOSED, AuctionStatus.CANCELLED):
                return []
        
        return []

    @classmethod
    async def create_auction(cls, db: AsyncSession, user: User, data: AuctionCreate) -> Auction:
        """Creates a new auction in SCHEDULED status after thorough validation."""
        auction_type = AuctionType(data.auction_type.value)

        # 1. Authorize creator & resolve organization linkage
        creator_role, partner_id, dealer_id = await cls.validate_creator_authorization(
            user=user,
            auction_type=auction_type,
            requested_partner_id=data.partner_id,
            requested_dealer_id=data.dealer_id,
            db=db,
        )

        resolved_hub_id = data.hub_id
        if auction_type == AuctionType.PARTNER_TO_DEALER:
            if resolved_hub_id is None:
                p_hub_res = await db.execute(
                    select(DeliveryHub.id).where(
                        DeliveryHub.partner_id == partner_id,
                        DeliveryHub.dealer_id.is_(None),
                        DeliveryHub.is_active == True,
                        DeliveryHub.is_primary == True,
                    )
                )
                resolved_hub_id = p_hub_res.scalars().first()
                if not resolved_hub_id:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="No default auction warehouse is configured for your partner account. Please designate a default warehouse in Warehouse Management before creating an auction.",
                    )
        elif creator_role == "DEALER" and resolved_hub_id is None:
            d_hub_res = await db.execute(
                select(DeliveryHub.id).where(
                    DeliveryHub.dealer_id == dealer_id,
                    DeliveryHub.partner_id.is_(None),
                    DeliveryHub.is_active == True,
                    DeliveryHub.is_primary == True,
                )
            )
            resolved_hub_id = d_hub_res.scalars().first()
            if not resolved_hub_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="No default auction warehouse is configured for your dealership. Please designate a default warehouse in Hub Management before creating an auction.",
                )

        # 2. Timing and pricing validation
        cls.validate_timing_and_pricing(
            total_qty=data.total_qty,
            min_bid_qty=data.min_bid_qty,
            mrp_per_unit=data.mrp_per_unit,
            min_bid_price=data.min_bid_price,
            bid_increment=data.bid_increment,
            deposit_enabled=data.deposit_enabled,
            deposit_amount=data.deposit_amount,
            balance_payment_period_days=data.balance_payment_period_days,
            scheduled_start_time=data.scheduled_start_time,
            scheduled_end_time=data.scheduled_end_time,
            is_create=True,
        )

        # 3. Product & inventory validation
        product = await cls.validate_product_and_inventory(
            db=db,
            product_id=data.product_id,
            total_qty=data.total_qty,
            creator_role=creator_role,
            dealer_id=dealer_id,
            partner_id=partner_id,
            hub_id=resolved_hub_id,
        )

        # 4. Construct Auction entity in SCHEDULED status
        auction = Auction(
            auction_type=auction_type,
            creator_id=user.id,
            creator_role=creator_role,
            partner_id=partner_id,
            dealer_id=dealer_id,
            title=data.title.strip(),
            description=data.description.strip() if data.description else None,
            terms_and_conditions=data.terms_and_conditions.strip() if data.terms_and_conditions else None,
            product_id=product.id,
            hub_id=resolved_hub_id,
            total_qty=data.total_qty,
            min_bid_qty=data.min_bid_qty,
            mrp_per_unit=data.mrp_per_unit,
            min_bid_price=data.min_bid_price,
            bid_increment=data.bid_increment,
            current_highest_bid=0.00,
            deposit_enabled=data.deposit_enabled,
            deposit_amount=data.deposit_amount if data.deposit_enabled else 0.00,
            balance_payment_period_days=data.balance_payment_period_days,
            scheduled_start_time=ensure_utc(data.scheduled_start_time),
            scheduled_end_time=ensure_utc(data.scheduled_end_time),
            publication_time=None,
            status=AuctionStatus.SCHEDULED,
        )

        db.add(auction)
        await db.commit()
        await db.refresh(auction)
        logger.info(f"Auction #{auction.id} created successfully by user #{user.id} ({creator_role})")
        return auction

    @classmethod
    async def list_auctions(
        cls,
        db: AsyncSession,
        current_user: Optional[User],
        my_auctions: bool = False,
        status_filter: Optional[AuctionStatus] = None,
        auction_type_filter: Optional[AuctionType] = None,
        product_id_filter: Optional[UUID] = None,
        phase_filter: Optional[str] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        search: Optional[str] = None,
        skip: int = 0,
        limit: int = 50,
    ) -> List[AuctionListItemResponse]:
        """
        Lists auctions with organization-level data isolation.
        - my_auctions=True: Returns creator-scoped auctions with all statuses.
        - my_auctions=False: Returns public/bidder eligible auctions (never SCHEDULED).
        """
        dealer = None
        is_customer = getattr(current_user, "is_customer", False) or (current_user is not None and not hasattr(current_user, "role"))
        if current_user and not is_customer:
            dealer = await cls.get_dealer_for_user(current_user, db)

        query = (
            select(Auction)
            .options(
                joinedload(Auction.product),
                joinedload(Auction.hub),
            )
            .order_by(Auction.created_at.desc())
        )

        is_admin = current_user and not is_customer and current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

        if my_auctions:
            if not current_user:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Authentication required to view creator auctions",
                )

            if is_admin:
                # Admin exclusively manages Type A auctions
                query = query.where(Auction.auction_type == AuctionType.PARTNER_TO_DEALER)
            elif current_user.partner_id and (
                current_user.role == UserRole.ADMIN or str(current_user.role.value).startswith("partner")
            ):
                query = query.where(
                    Auction.partner_id == current_user.partner_id,
                    Auction.creator_role.in_(["PARTNER", "ADMIN"]),
                    Auction.auction_type == AuctionType.PARTNER_TO_DEALER,
                )
            elif dealer:
                # Dealer manages their own Type B auctions
                query = query.where(
                    Auction.dealer_id == dealer.id,
                    Auction.auction_type == AuctionType.DEALER_TO_CUSTOMER,
                )
            else:
                # User has no partner or dealer affiliation
                query = query.where(Auction.creator_id == current_user.id)

        else:
            # Public / Bidder view: NEVER expose SCHEDULED auctions
            query = query.where(
                Auction.status.in_([AuctionStatus.PUBLISHED, AuctionStatus.ACTIVE, AuctionStatus.CLOSED])
            )

            # Audience isolation
            if is_admin:
                # Admins can view both PARTNER_TO_DEALER and DEALER_TO_CUSTOMER auctions
                pass
            elif current_user and dealer:
                # Dealer can bid on PARTNER_TO_DEALER auctions, or view DEALER_TO_CUSTOMER auctions
                query = query.where(
                    or_(
                        Auction.auction_type == AuctionType.PARTNER_TO_DEALER,
                        Auction.auction_type == AuctionType.DEALER_TO_CUSTOMER,
                    )
                )
            else:
                # Customers & anonymous public can ONLY see DEALER_TO_CUSTOMER auctions
                query = query.where(Auction.auction_type == AuctionType.DEALER_TO_CUSTOMER)

        if status_filter:
            query = query.where(Auction.status == status_filter)
        if auction_type_filter:
            query = query.where(Auction.auction_type == auction_type_filter)
        if product_id_filter:
            query = query.where(Auction.product_id == product_id_filter)

        # Phase filter: ALL, UPCOMING, ONGOING, CONCLUDED, WON
        if phase_filter:
            phase_norm = phase_filter.strip().upper()
            if phase_norm == "UPCOMING":
                query = query.where(Auction.status.in_([AuctionStatus.SCHEDULED, AuctionStatus.PUBLISHED]))
            elif phase_norm == "ONGOING":
                query = query.where(Auction.status == AuctionStatus.ACTIVE)
            elif phase_norm == "CONCLUDED":
                query = query.where(Auction.status == AuctionStatus.CLOSED)
            elif phase_norm == "WON":
                if current_user and dealer and not is_customer:
                    won_subq = select(AuctionWinner.auction_id).where(
                        AuctionWinner.dealer_id == dealer.id,
                        AuctionWinner.allocated_qty > 0,
                    )
                    query = query.where(Auction.status == AuctionStatus.CLOSED, Auction.id.in_(won_subq))
                elif current_user and is_customer:
                    won_subq = select(AuctionWinner.auction_id).where(
                        AuctionWinner.customer_id == current_user.id,
                        AuctionWinner.allocated_qty > 0,
                    )
                    query = query.where(Auction.status == AuctionStatus.CLOSED, Auction.id.in_(won_subq))
                else:
                    return []
            elif phase_norm != "ALL":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid phase filter. Must be one of: ALL, UPCOMING, ONGOING, CONCLUDED, WON",
                )

        # Date range filter on Auction.scheduled_start_time (UTC day boundaries)
        if start_date and end_date and end_date < start_date:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="End date cannot be earlier than start date",
            )
        if start_date:
            start_dt = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
            query = query.where(Auction.scheduled_start_time >= start_dt)
        if end_date:
            end_dt = datetime.combine(end_date, time.max, tzinfo=timezone.utc)
            query = query.where(Auction.scheduled_start_time <= end_dt)

        # Search by auction title, auction ID, or product name
        if search and search.strip():
            term = f"%{search.strip()}%"
            query = query.where(
                or_(
                    Auction.title.ilike(term),
                    cast(Auction.id, String).ilike(term),
                    Auction.product.has(Product.name.ilike(term)),
                )
            )

        query = query.offset(skip).limit(limit)
        res = await db.execute(query)
        auctions = res.scalars().unique().all()

        # Batch lifecycle synchronization
        now = datetime.now(timezone.utc)
        sync_needed = False
        for a in auctions:
            if cls.sync_auction_lifecycle(a, now):
                sync_needed = True

        if sync_needed:
            await db.commit()

        # Aggregate registration counts, current user's registration, and current user's winner records
        auction_ids = [a.id for a in auctions]
        reg_counts = {}
        my_regs = {}
        my_winners: Dict[UUID, AuctionWinner] = {}
        if auction_ids:
            reg_res = await db.execute(
                select(
                    UnifiedAuctionRegistration.auction_id,
                    func.count(UnifiedAuctionRegistration.id),
                )
                .where(UnifiedAuctionRegistration.auction_id.in_(auction_ids))
                .group_by(UnifiedAuctionRegistration.auction_id)
            )
            for aid, cnt in reg_res.all():
                reg_counts[aid] = cnt

            if current_user:
                my_reg_query = select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id.in_(auction_ids)
                )
                if is_customer:
                    my_reg_query = my_reg_query.where(UnifiedAuctionRegistration.customer_id == current_user.id)
                elif dealer:
                    my_reg_query = my_reg_query.where(UnifiedAuctionRegistration.dealer_id == dealer.id)
                else:
                    my_reg_query = my_reg_query.where(UnifiedAuctionRegistration.bidder_user_id == current_user.id)

                my_reg_res = await db.execute(my_reg_query)
                for mr in my_reg_res.scalars().all():
                    my_regs[mr.auction_id] = mr

                if is_customer or dealer:
                    win_q = select(AuctionWinner).where(
                        AuctionWinner.auction_id.in_(auction_ids),
                        AuctionWinner.allocated_qty > 0,
                    )
                    if is_customer:
                        win_q = win_q.where(AuctionWinner.customer_id == current_user.id)
                    else:
                        win_q = win_q.where(AuctionWinner.dealer_id == dealer.id)
                    win_res = await db.execute(win_q)
                    for mw in win_res.scalars().all():
                        my_winners[mw.auction_id] = mw

        result = []
        for a in auctions:
            product_img = None
            product_unit = "units"
            if a.product:
                if a.product.images and len(a.product.images) > 0:
                    product_img = a.product.images[0]
                product_unit = (
                    getattr(a.product, "unit_of_measurement", None)
                    or getattr(a.product, "unit", None)
                    or ((a.product.attributes or {}).get("unit") if a.product.attributes else None)
                    or ((a.product.attributes or {}).get("unit_of_measurement") if a.product.attributes else None)
                    or "units"
                )

            actions = cls.get_available_actions(a, current_user, dealer)

            item = AuctionListItemResponse(
                id=a.id,
                title=a.title,
                description=a.description,
                auction_type=AuctionTypeEnum(a.auction_type.value),
                product_id=a.product_id,
                product_name=a.product.name if a.product else None,
                product_image=product_img,
                product_unit=product_unit,
                hub_id=a.hub_id,
                hub_name=a.hub.name if a.hub else None,
                total_qty=a.total_qty,
                min_bid_qty=a.min_bid_qty,
                mrp_per_unit=float(a.mrp_per_unit),
                min_bid_price=float(a.min_bid_price),
                bid_increment=float(a.bid_increment),
                current_highest_bid=float(a.current_highest_bid or 0.0),
                deposit_enabled=a.deposit_enabled,
                deposit_amount=float(a.deposit_amount or 0.0),
                balance_payment_period_days=a.balance_payment_period_days,
                scheduled_start_time=a.scheduled_start_time,
                scheduled_end_time=a.scheduled_end_time,
                publication_time=a.publication_time,
                status=AuctionStatusEnum(a.status.value),
                registered_bidder_count=reg_counts.get(a.id, 0),
                available_actions=actions,
                my_registration_status=my_regs[a.id].registration_status.value if a.id in my_regs else None,
                my_deposit_status=my_regs[a.id].deposit_status.value if a.id in my_regs else None,
                my_winning_qty=my_winners[a.id].allocated_qty if a.id in my_winners else None,
                my_winning_bid_amount=float(my_winners[a.id].winning_bid_price) if a.id in my_winners else None,
                my_winner_payment_status=my_winners[a.id].payment_status.value if a.id in my_winners else None,
                my_balance_payable=float(my_winners[a.id].balance_payable) if a.id in my_winners else None,
                my_balance_payment_deadline=my_winners[a.id].balance_payment_deadline if a.id in my_winners else None,
                my_is_defaulted=bool(my_winners[a.id].is_defaulted) if a.id in my_winners else None,
                my_total_payable=float(my_winners[a.id].total_payable) if a.id in my_winners else None,
                my_deposit_applied=float(my_winners[a.id].deposit_applied) if a.id in my_winners else None,
                my_winner_id=my_winners[a.id].id if a.id in my_winners else None,
                my_order_id=my_winners[a.id].order_id if a.id in my_winners else None,
                created_at=a.created_at,
            )
            result.append(item)

        return result

    @classmethod
    async def get_auction_detail(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Optional[User],
    ) -> AuctionDetailResponse:
        """Returns complete auction details while strictly protecting private bidder data."""
        res = await db.execute(
            select(Auction)
            .options(
                joinedload(Auction.product),
                joinedload(Auction.hub),
            )
            .where(Auction.id == auction_id)
        )
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # Lifecycle synchronization
        if cls.sync_auction_lifecycle(auction):
            await db.commit()
            await db.refresh(auction)

        dealer = None
        if current_user:
            dealer = await cls.get_dealer_for_user(current_user, db)

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        is_admin = False
        if current_user and not is_customer:
            is_admin = current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

        is_creator = False
        if is_admin:
            is_creator = True
        elif current_user and not is_customer:
            if auction.creator_role == "PARTNER" and getattr(current_user, "partner_id", None) == auction.partner_id:
                is_creator = True
            elif auction.creator_role == "DEALER" and dealer and auction.dealer_id == dealer.id:
                is_creator = True
            elif auction.creator_id == current_user.id:
                is_creator = True

        # Non-creators cannot view SCHEDULED auctions
        if auction.status == AuctionStatus.SCHEDULED and not is_creator:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Auction not found or has not been published yet",
            )

        # Audience isolation: Customers & anonymous public CANNOT view PARTNER_TO_DEALER auctions
        if auction.auction_type == AuctionType.PARTNER_TO_DEALER:
            if not current_user or is_customer or not (dealer or is_admin or is_creator):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Auction not found",
                )

        # Get registration count
        reg_cnt_res = await db.execute(
            select(func.count(UnifiedAuctionRegistration.id)).where(
                UnifiedAuctionRegistration.auction_id == auction.id
            )
        )
        reg_count = reg_cnt_res.scalar() or 0

        # Sample deposit calculation for MOQ
        deposit_calc = None
        if auction.deposit_enabled:
            calc_dict = await cls.calculate_registration_deposit(
                db, auction, auction.min_bid_qty, strict_state_validation=False
            )
            deposit_calc = DepositCalculationResponse(
                deposit_amount=calc_dict["deposit_amount"],
                gst_amount=calc_dict["gst_amount"],
                total_deposit=calc_dict["total_deposit"],
                cgst_amount=calc_dict.get("cgst_amount"),
                sgst_amount=calc_dict.get("sgst_amount"),
                igst_amount=calc_dict.get("igst_amount"),
                is_inter_state=calc_dict.get("is_inter_state"),
            )

        product_img = None
        product_details = None
        product_unit = "units"
        if auction.product:
            if auction.product.images and len(auction.product.images) > 0:
                product_img = auction.product.images[0]
            product_unit = (
                getattr(auction.product, "unit_of_measurement", None)
                or getattr(auction.product, "unit", None)
                or ((auction.product.attributes or {}).get("unit") if auction.product.attributes else None)
                or ((auction.product.attributes or {}).get("unit_of_measurement") if auction.product.attributes else None)
                or "units"
            )
            product_details = {
                "id": str(auction.product.id),
                "name": auction.product.name,
                "description": auction.product.description,
                "hsn_code": auction.product.hsn_code,
                "images": auction.product.images or [],
                "dealer_price": auction.product.dealer_price,
                "mrp": auction.product.mrp,
                "unit": product_unit,
            }

        hub_details = None
        if auction.hub:
            hub_details = {
                "id": auction.hub.id,
                "name": auction.hub.name,
                "city": auction.hub.city,
                "state": auction.hub.state,
                "address": auction.hub.address,
            }

        # Current user's registration
        my_reg_status = None
        my_dep_status = None
        if current_user:
            my_r_query = select(UnifiedAuctionRegistration).where(
                UnifiedAuctionRegistration.auction_id == auction.id
            )
            if is_customer:
                my_r_query = my_r_query.where(UnifiedAuctionRegistration.customer_id == current_user.id)
            elif dealer:
                my_r_query = my_r_query.where(UnifiedAuctionRegistration.dealer_id == dealer.id)
            else:
                my_r_query = my_r_query.where(UnifiedAuctionRegistration.bidder_user_id == current_user.id)

            my_r_res = await db.execute(my_r_query)
            my_r = my_r_res.scalar_one_or_none()
            if my_r:
                my_reg_status = my_r.registration_status.value
                my_dep_status = my_r.deposit_status.value

        actions = cls.get_available_actions(auction, current_user, dealer)

        return AuctionDetailResponse(
            id=auction.id,
            title=auction.title,
            description=auction.description,
            terms_and_conditions=auction.terms_and_conditions,
            auction_type=AuctionTypeEnum(auction.auction_type.value),
            product_id=auction.product_id,
            product_name=auction.product.name if auction.product else None,
            product_image=product_img,
            product_unit=product_unit,
            hub_id=auction.hub_id,
            hub_name=auction.hub.name if auction.hub else None,
            total_qty=auction.total_qty,
            min_bid_qty=auction.min_bid_qty,
            mrp_per_unit=float(auction.mrp_per_unit),
            min_bid_price=float(auction.min_bid_price),
            bid_increment=float(auction.bid_increment),
            current_highest_bid=float(auction.current_highest_bid or 0.0),
            deposit_enabled=auction.deposit_enabled,
            deposit_amount=float(auction.deposit_amount or 0.0),
            balance_payment_period_days=auction.balance_payment_period_days,
            scheduled_start_time=auction.scheduled_start_time,
            scheduled_end_time=auction.scheduled_end_time,
            publication_time=auction.publication_time,
            status=AuctionStatusEnum(auction.status.value),
            registered_bidder_count=reg_count,
            available_actions=actions,
            my_registration_status=my_reg_status,
            my_deposit_status=my_dep_status,
            creator_role=auction.creator_role if is_creator else None,
            creator_id=auction.creator_id if is_creator else None,
            partner_id=auction.partner_id if is_creator else None,
            dealer_id=auction.dealer_id if is_creator else None,
            deposit_calculation_sample=deposit_calc,
            product_details=product_details,
            hub_details=hub_details,
            created_at=auction.created_at,
            updated_at=auction.updated_at,
        )

    @classmethod
    async def edit_auction(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        user: User,
        data: AuctionUpdate,
    ) -> Auction:
        """
        Only auctions in SCHEDULED status can be edited.
        Validates ownership and all updated fields.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # 1. Ownership enforcement
        if not user or not hasattr(user, "role") or getattr(user, "is_customer", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Customer users cannot edit auctions",
            )
        is_admin = user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(user, db)

        if is_admin:
            if auction.auction_type != AuctionType.PARTNER_TO_DEALER:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Platform administrators cannot edit Dealer to Customer (Type B) auctions. Admin is exclusively responsible for Type A auctions.",
                )
        else:
            if auction.creator_role == "PARTNER":
                if not user.partner_id or auction.partner_id != user.partner_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You are not authorized to edit this partner's auction",
                    )
            elif auction.creator_role == "DEALER":
                if not dealer or auction.dealer_id != dealer.id or auction.auction_type != AuctionType.DEALER_TO_CUSTOMER:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You are not authorized to edit this dealer's auction",
                    )
            elif auction.creator_id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized to edit this auction",
                )

        # 2. Status precondition: Only SCHEDULED can be edited
        if auction.status != AuctionStatus.SCHEDULED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Only auctions in SCHEDULED status can be edited. Current status is '{auction.status.value}'.",
            )

        # 3. Assemble target values
        new_total_qty = data.total_qty if data.total_qty is not None else auction.total_qty
        new_min_bid_qty = data.min_bid_qty if data.min_bid_qty is not None else auction.min_bid_qty
        new_mrp = data.mrp_per_unit if data.mrp_per_unit is not None else float(auction.mrp_per_unit)
        new_min_bid = data.min_bid_price if data.min_bid_price is not None else float(auction.min_bid_price)
        new_inc = data.bid_increment if data.bid_increment is not None else float(auction.bid_increment)
        new_dep_enabled = data.deposit_enabled if data.deposit_enabled is not None else auction.deposit_enabled
        new_dep_amount = data.deposit_amount if data.deposit_amount is not None else float(auction.deposit_amount)
        new_bal_period = data.balance_payment_period_days if data.balance_payment_period_days is not None else auction.balance_payment_period_days
        new_start = data.scheduled_start_time if data.scheduled_start_time is not None else auction.scheduled_start_time
        new_end = data.scheduled_end_time if data.scheduled_end_time is not None else auction.scheduled_end_time
        new_product_id = data.product_id if data.product_id is not None else auction.product_id
        new_hub_id = data.hub_id if data.hub_id is not None else auction.hub_id

        # 4. Validate constraints
        cls.validate_timing_and_pricing(
            total_qty=new_total_qty,
            min_bid_qty=new_min_bid_qty,
            mrp_per_unit=new_mrp,
            min_bid_price=new_min_bid,
            bid_increment=new_inc,
            deposit_enabled=new_dep_enabled,
            deposit_amount=new_dep_amount,
            balance_payment_period_days=new_bal_period,
            scheduled_start_time=new_start,
            scheduled_end_time=new_end,
            is_create=False,
        )

        # 5. Product and stock validation if quantity, product, or hub changed
        if (
            new_product_id != auction.product_id
            or new_total_qty != auction.total_qty
            or new_hub_id != auction.hub_id
        ):
            await cls.validate_product_and_inventory(
                db=db,
                product_id=new_product_id,
                total_qty=new_total_qty,
                creator_role=auction.creator_role,
                dealer_id=auction.dealer_id,
                partner_id=auction.partner_id,
                hub_id=new_hub_id,
                exclude_auction_id=auction.id,
            )

        # 6. Apply updates (Creator identity, creator_role, partner_id, dealer_id are IMMUTABLE)
        if data.title is not None:
            auction.title = data.title.strip()
        if data.description is not None:
            auction.description = data.description.strip() if data.description else None
        if data.terms_and_conditions is not None:
            auction.terms_and_conditions = data.terms_and_conditions.strip() if data.terms_and_conditions else None
        if data.product_id is not None:
            auction.product_id = data.product_id
        auction.hub_id = new_hub_id
        if data.total_qty is not None:
            auction.total_qty = data.total_qty
        if data.min_bid_qty is not None:
            auction.min_bid_qty = data.min_bid_qty
        if data.mrp_per_unit is not None:
            auction.mrp_per_unit = data.mrp_per_unit
        if data.min_bid_price is not None:
            auction.min_bid_price = data.min_bid_price
        if data.bid_increment is not None:
            auction.bid_increment = data.bid_increment
        if data.deposit_enabled is not None:
            auction.deposit_enabled = data.deposit_enabled
            if not data.deposit_enabled:
                auction.deposit_amount = 0.00
        if data.deposit_amount is not None and auction.deposit_enabled:
            auction.deposit_amount = data.deposit_amount
        if data.balance_payment_period_days is not None:
            auction.balance_payment_period_days = data.balance_payment_period_days
        if data.scheduled_start_time is not None:
            auction.scheduled_start_time = ensure_utc(data.scheduled_start_time)
        if data.scheduled_end_time is not None:
            auction.scheduled_end_time = ensure_utc(data.scheduled_end_time)

        await db.commit()
        await db.refresh(auction)
        logger.info(f"Auction #{auction.id} updated by user #{user.id}")
        return auction

    @classmethod
    async def publish_auction(cls, db: AsyncSession, auction_id: UUID, user: User) -> Auction:
        """
        Only SCHEDULED auctions can be published.
        Sets status=PUBLISHED, records publication timestamp.
        Does NOT automatically activate bidding.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # 1. Ownership enforcement
        if not user or not hasattr(user, "role") or getattr(user, "is_customer", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Customer users cannot publish auctions",
            )
        is_admin = user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(user, db)

        if is_admin:
            if auction.auction_type != AuctionType.PARTNER_TO_DEALER:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Platform administrators cannot publish Dealer to Customer (Type B) auctions. Admin is exclusively responsible for Type A auctions.",
                )
        else:
            if auction.creator_role == "PARTNER":
                if not user.partner_id or auction.partner_id != user.partner_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You are not authorized to publish this partner's auction",
                    )
            elif auction.creator_role == "DEALER":
                if not dealer or auction.dealer_id != dealer.id or auction.auction_type != AuctionType.DEALER_TO_CUSTOMER:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You are not authorized to publish this dealer's auction",
                    )
            elif auction.creator_id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized to publish this auction",
                )

        # 2. Status precondition
        if auction.status == AuctionStatus.PUBLISHED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Auction is already published",
            )
        if auction.status != AuctionStatus.SCHEDULED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot publish auction with status '{auction.status.value}'. Only SCHEDULED auctions can be published.",
            )

        # 3. Concurrency-safe inventory verification and ring-fencing
        # Lock ProductInventory rows with FOR UPDATE to prevent race conditions during publication
        physical_stock, committed_stock, available_stock = await cls.get_available_uncommitted_inventory(
            db=db,
            product_id=auction.product_id,
            hub_id=auction.hub_id,
            exclude_auction_id=auction.id,
            for_update=True,
        )
        if available_stock < auction.total_qty:
            location_str = f"at hub #{auction.hub_id}" if auction.hub_id else "across hubs"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot publish auction #{auction.id}: insufficient uncommitted inventory {location_str}. Available: {available_stock} (Physical: {physical_stock}, Committed: {committed_stock}), requested: {auction.total_qty}. Inventory may have been purchased or ring-fenced by another auction.",
            )

        # 4. Transition to PUBLISHED
        now_utc = datetime.now(timezone.utc)
        auction.status = AuctionStatus.PUBLISHED
        auction.publication_time = now_utc

        # Record reservation audit in StockMovement
        try:
            db.add(
                StockMovement(
                    product_id=auction.product_id,
                    movement_type=MovementType.RESERVATION,
                    quantity=-auction.total_qty,
                    stock_before=physical_stock,
                    stock_after=physical_stock,
                    reference_id=None,
                    reference_type="auction",
                    hub_id=auction.hub_id,
                    user_id=user.id if hasattr(user, "id") and isinstance(user.id, int) else None,
                    notes=f"Ring-fenced {auction.total_qty} units for published auction #{auction.id}",
                )
            )
        except Exception as e:
            logger.warning(f"Could not record StockMovement reservation: {e}")

        # 5. Trigger in-app notification if service is available
        try:
            from services.notification import AppNotificationService
            from models import NotificationType
            await AppNotificationService.create_notification(
                db=db,
                user_id=user.id,
                type=NotificationType.PROMOTIONAL,
                title="Auction Published",
                message=f"Auction '{auction.title}' has been successfully published and is now visible to eligible bidders.",
                data={"auction_id": str(auction.id)},
            )
        except Exception as e:
            logger.warning(f"Notification dispatch failed during auction publication: {e}")

        await db.commit()
        await db.refresh(auction)
        logger.info(f"Auction #{auction.id} published by user #{user.id}")
        return auction

    @classmethod
    async def cancel_auction(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        user: User,
        reason: Optional[str] = None,
    ) -> Auction:
        """
        Only SCHEDULED and PUBLISHED auctions can be cancelled.
        ACTIVE auctions CANNOT be cancelled.
        Safely transitions existing registrations to CANCELLED without deleting records.
        Releases ring-fenced inventory back to available retail stock.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # 1. Ownership enforcement
        if not user or not hasattr(user, "role") or getattr(user, "is_customer", False):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Customer users cannot cancel auctions",
            )
        is_admin = user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(user, db)

        if is_admin:
            if auction.auction_type != AuctionType.PARTNER_TO_DEALER:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Platform administrators cannot cancel Dealer to Customer (Type B) auctions. Admin is exclusively responsible for Type A auctions.",
                )
        else:
            if auction.creator_role == "PARTNER":
                if not user.partner_id or auction.partner_id != user.partner_id:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You are not authorized to cancel this partner's auction",
                    )
            elif auction.creator_role == "DEALER":
                if not dealer or auction.dealer_id != dealer.id or auction.auction_type != AuctionType.DEALER_TO_CUSTOMER:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="You are not authorized to cancel this dealer's auction",
                    )
            elif auction.creator_id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized to cancel this auction",
                )

        # 2. Status precondition
        if auction.status == AuctionStatus.ACTIVE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Active auctions cannot be cancelled once bidding has started",
            )
        if auction.status not in (AuctionStatus.SCHEDULED, AuctionStatus.PUBLISHED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot cancel auction with status '{auction.status.value}'. Only SCHEDULED and PUBLISHED auctions can be cancelled.",
            )

        was_published = auction.status == AuctionStatus.PUBLISHED

        # 3. Transition registrations safely (Zero data loss)
        await db.execute(
            update(UnifiedAuctionRegistration)
            .where(UnifiedAuctionRegistration.auction_id == auction.id)
            .values(registration_status=RegistrationStatus.CANCELLED)
        )

        # 4. Set auction status to CANCELLED (atomically releases ring-fenced stock)
        auction.status = AuctionStatus.CANCELLED

        # 5. Record release audit in StockMovement if previously ring-fenced
        if was_published:
            try:
                db.add(
                    StockMovement(
                        product_id=auction.product_id,
                        movement_type=MovementType.RELEASE,
                        quantity=auction.total_qty,
                        stock_before=0,
                        stock_after=0,
                        reference_id=None,
                        reference_type="auction",
                        hub_id=auction.hub_id,
                        user_id=user.id if hasattr(user, "id") and isinstance(user.id, int) else None,
                        notes=f"Released {auction.total_qty} ring-fenced units due to cancellation of auction #{auction.id}",
                    )
                )
            except Exception as e:
                logger.warning(f"Could not record StockMovement release: {e}")

        await db.commit()
        await db.refresh(auction)
        logger.info(f"Auction #{auction.id} cancelled by user #{user.id}. Reason: {reason}")
        return auction

    @classmethod
    async def sync_all_active_auctions(cls, db: AsyncSession) -> int:
        """
        Background synchronization task: queries PUBLISHED and ACTIVE auctions
        and advances their status based on current UTC time.
        When an auction reaches its scheduled end time, it is closed via close_auction,
        finalizing winner allocations and releasing unallocated stock.
        """
        now = datetime.now(timezone.utc)
        res = await db.execute(
            select(Auction).where(
                Auction.status.in_([AuctionStatus.PUBLISHED, AuctionStatus.ACTIVE])
            )
        )
        auctions = res.scalars().all()
        transition_count = 0
        for a in auctions:
            end_utc = ensure_utc(a.scheduled_end_time)
            start_utc = ensure_utc(a.scheduled_start_time)
            if now >= end_utc:
                await cls.close_auction(db, a.id, for_update=False)
                transition_count += 1
            elif a.status == AuctionStatus.PUBLISHED and now >= start_utc:
                a.status = AuctionStatus.ACTIVE
                transition_count += 1

        if transition_count > 0:
            await db.commit()
            logger.info(f"Synchronized {transition_count} auction lifecycle states at {now}")

        # 2. Auto-forfeit winners whose balance payment deadline has expired
        exp_res = await db.execute(
            select(AuctionWinner)
            .options(selectinload(AuctionWinner.auction), selectinload(AuctionWinner.registration))
            .where(
                AuctionWinner.payment_status == WinnerPaymentStatus.PENDING,
                AuctionWinner.is_defaulted == False,
                AuctionWinner.order_id.is_(None),
                AuctionWinner.balance_payment_deadline.isnot(None),
                AuctionWinner.balance_payment_deadline < now,
            )
        )
        expired_winners = exp_res.scalars().all()
        for w in expired_winners:
            if w.payment_status == WinnerPaymentStatus.PAID or w.order_id is not None:
                continue
            if w.balance_payment_deadline and ensure_utc(w.balance_payment_deadline) >= now:
                continue
            has_paid_dep = bool(
                w.auction
                and w.auction.deposit_enabled
                and w.registration
                and w.registration.deposit_status == DepositPaymentStatus.PAID
                and Decimal(str(w.registration.total_deposit_paid or 0)) > Decimal("0.00")
            )
            w.is_defaulted = True
            w.deposit_forfeited = has_paid_dep
            w.payment_status = WinnerPaymentStatus.DEFAULTED
            w.defaulted_at = now
            if has_paid_dep and w.registration:
                w.registration.deposit_status = DepositPaymentStatus.FORFEITED
            if w.auction:
                db.add(
                    StockMovement(
                        product_id=w.auction.product_id,
                        movement_type=MovementType.RELEASE,
                        quantity=w.allocated_qty,
                        stock_before=0,
                        stock_after=0,
                        reference_id=None,
                        reference_type="auction_winner_default",
                        hub_id=w.auction.hub_id,
                        notes=f"Auto-forfeited expired balance deadline for winner #{w.id}",
                    )
                )
            if has_paid_dep:
                try:
                    async with db.begin_nested():
                        await cls.ensure_forfeiture_receipt(db, w)
                except Exception as fe:
                    logger.warning(f"Could not generate forfeiture receipt during sweep for winner #{w.id}: {fe}")
            transition_count += 1

        # 3. T+1 Deposit Refund Sweep for non-participants & non-winners after auction closure
        from sqlalchemy import func as sa_func
        t_plus_1_cutoff = now - timedelta(days=1)
        closed_res = await db.execute(
            select(Auction).where(
                Auction.status == AuctionStatus.CLOSED,
                sa_func.coalesce(Auction.closed_at, Auction.scheduled_end_time) <= t_plus_1_cutoff,
            )
        )
        for ca in closed_res.scalars().all():
            win_reg_rows = await db.execute(
                select(AuctionWinner.registration_id).where(AuctionWinner.auction_id == ca.id)
            )
            winner_reg_ids = {r[0] for r in win_reg_rows.all()}
            unrefunded_regs = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == ca.id,
                    UnifiedAuctionRegistration.deposit_status.in_([
                        DepositPaymentStatus.PAID,
                        DepositPaymentStatus.REFUND_PENDING,
                        DepositPaymentStatus.REFUND_FAILED,
                    ]),
                )
            )
            for reg in unrefunded_regs.scalars().all():
                if reg.id in winner_reg_ids:
                    continue
                dep_pay = None
                if reg.payment_id:
                    dp_res = await db.execute(select(Payment).where(Payment.id == reg.payment_id))
                    dep_pay = dp_res.scalar_one_or_none()
                if dep_pay and dep_pay.refund_status != "REFUNDED":
                    try:
                        provider = get_payment_provider()
                        ref_res = await provider.initiate_refund(
                            gateway_payment_id=dep_pay.transaction_id,
                            amount_inr=Decimal(str(reg.total_deposit_paid or dep_pay.amount or 0)),
                            reason=f"T+1 deposit refund for non-winning/non-participating registration #{reg.id}",
                            simulate_success=True,
                        )
                        dep_pay.refund_transaction_id = ref_res.get("refund_transaction_id")
                        dep_pay.refund_amount = float(ref_res.get("amount", 0.0))
                        dep_pay.refund_reason = ref_res.get("reason")
                        dep_pay.refund_status = ref_res.get("refund_status")
                        if ref_res.get("refunded"):
                            dep_pay.status = PaymentStatus.REFUNDED
                            dep_pay.refunded_at = ref_res.get("refunded_at") or now
                            reg.deposit_status = DepositPaymentStatus.REFUNDED
                        else:
                            dep_pay.status = PaymentStatus.REFUND_PENDING
                            reg.deposit_status = DepositPaymentStatus.REFUND_FAILED
                    except Exception as re_err:
                        logger.warning(f"T+1 refund failed for reg #{reg.id}: {re_err}")
                        dep_pay.status = PaymentStatus.REFUND_PENDING
                        dep_pay.refund_status = "FAILED"
                        reg.deposit_status = DepositPaymentStatus.REFUND_FAILED
                elif dep_pay and dep_pay.refund_status == "REFUNDED":
                    reg.deposit_status = DepositPaymentStatus.REFUNDED
                elif not dep_pay:
                    reg.deposit_status = DepositPaymentStatus.REFUNDED
                transition_count += 1

        if expired_winners or transition_count > 0:
            await db.commit()

        return transition_count

    @staticmethod
    def mask_customer_name(full_name: Optional[str]) -> str:
        """Masks customer name for creator visibility (e.g. 'John D***')."""
        if not full_name:
            return "Customer"
        parts = full_name.strip().split()
        if len(parts) > 1:
            return f"{parts[0]} {parts[1][0]}***"
        elif len(full_name) > 2:
            return f"{full_name[:2]}***"
        return full_name

    @classmethod
    async def close_auction(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        for_update: bool = True,
    ) -> Auction:
        """
        Transitions an auction to CLOSED status, finalizes winning allocations,
        creates AuctionWinner records with balance payment deadlines,
        and releases any unallocated stock via StockMovement audit records.
        Protects winning allocations from ordinary retail checkout.
        """
        query = select(Auction).where(Auction.id == auction_id)
        if for_update:
            query = query.with_for_update()
        res = await db.execute(query)
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        if auction.status == AuctionStatus.CLOSED:
            if auction.closed_at is None:
                auction.closed_at = datetime.now(timezone.utc)
                await db.commit()
                await db.refresh(auction)
            return auction

        if auction.status not in (AuctionStatus.ACTIVE, AuctionStatus.PUBLISHED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot close auction with status '{auction.status.value}'",
            )

        now_utc = datetime.now(timezone.utc)
        actual_closed_at = ensure_utc(auction.closed_at) or now_utc
        auction.status = AuctionStatus.CLOSED
        auction.closed_at = actual_closed_at

        # 1. Fetch all active bids, ordered by price desc, created_at asc
        bids_res = await db.execute(
            select(UnifiedAuctionBid)
            .options(
                joinedload(UnifiedAuctionBid.registration).joinedload(UnifiedAuctionRegistration.delivery_hub),
                joinedload(UnifiedAuctionBid.registration).joinedload(UnifiedAuctionRegistration.delivery_address),
            )
            .where(
                UnifiedAuctionBid.auction_id == auction.id,
                UnifiedAuctionBid.is_active == True,
            )
            .order_by(
                UnifiedAuctionBid.bid_amount.desc(),
                UnifiedAuctionBid.created_at.asc(),
                UnifiedAuctionBid.id.asc(),
            )
        )
        bids = bids_res.scalars().all()

        # 2. Process winning vs losing bids and create AuctionWinner records
        total_allocated = 0
        payment_period_days = auction.balance_payment_period_days or 15
        deadline = actual_closed_at + timedelta(days=payment_period_days)

        for bid in bids:
            if bid.is_winning and bid.allocated_qty > 0:
                total_allocated += bid.allocated_qty
                bid.status = BidStatus.ALLOCATED

                # Check if AuctionWinner already exists for this bid
                w_res = await db.execute(
                    select(AuctionWinner).where(AuctionWinner.bid_id == bid.id)
                )
                existing_winner = w_res.scalar_one_or_none()
                if not existing_winner:
                    reg = bid.registration
                    fin = await cls.calculate_winner_financials(
                        db=db,
                        auction=auction,
                        winning_bid_price=bid.bid_amount,
                        allocated_qty=bid.allocated_qty,
                        reg=reg,
                    )
                    balance_payable = fin["balance_payable"]

                    winner = AuctionWinner(
                        auction_id=auction.id,
                        bid_id=bid.id,
                        registration_id=bid.registration_id,
                        bidder_type=bid.bidder_type,
                        customer_id=bid.customer_id,
                        dealer_id=bid.dealer_id,
                        winning_bid_price=bid.bid_amount,
                        allocated_qty=bid.allocated_qty,
                        taxable_amount=fin["taxable_amount"],
                        gst_rate=fin["gst_rate"],
                        gst_amount=fin["gst_amount"],
                        cgst_amount=fin["cgst_amount"],
                        sgst_amount=fin["sgst_amount"],
                        igst_amount=fin["igst_amount"],
                        is_inter_state=fin["is_inter_state"],
                        total_payable=fin["total_payable"],
                        deposit_applied=fin["deposit_applied"],
                        balance_payable=balance_payable,
                        balance_paid=Decimal("0.00"),
                        balance_payment_deadline=deadline,
                        order_id=None,
                        payment_status=WinnerPaymentStatus.PENDING,
                        is_defaulted=False,
                        deposit_forfeited=False,
                    )
                    db.add(winner)
                    # Notify winner
                    try:
                        await AppNotificationService.create_notification(
                            db=db,
                            user_id=reg.bidder_user_id if reg and bid.bidder_type == BidderType.DEALER else None,
                            customer_id=bid.customer_id if bid.bidder_type == BidderType.CUSTOMER else None,
                            type=NotificationType.AUCTION_WON,
                            title=f"Auction Won: {auction.title}",
                            message=f"Congratulations! You won {bid.allocated_qty} units at ₹{bid.bid_amount}/unit. Please complete your balance payment of ₹{balance_payable} before {deadline.strftime('%d %b %Y')}.",
                            data={"auction_id": str(auction.id), "allocated_qty": bid.allocated_qty, "balance_payable": float(balance_payable)},
                        )
                    except Exception as ne:
                        logger.warning(f"Could not send AUCTION_WON notification: {ne}")
            else:
                bid.status = BidStatus.LOST
                if bid.registration and bid.registration.deposit_status == DepositPaymentStatus.PAID:
                    reg = bid.registration
                    dep_pay = None
                    if reg.payment_id:
                        dp_res = await db.execute(select(Payment).where(Payment.id == reg.payment_id))
                        dep_pay = dp_res.scalar_one_or_none()
                    if dep_pay and dep_pay.refund_status != "REFUNDED":
                        try:
                            provider = get_payment_provider()
                            ref_res = await provider.initiate_refund(
                                gateway_payment_id=dep_pay.transaction_id,
                                amount_inr=Decimal(str(reg.total_deposit_paid or dep_pay.amount or 0)),
                                reason=f"Auction #{auction.id} closed - non-winning bidder deposit refund",
                                simulate_success=True,
                            )
                            dep_pay.refund_transaction_id = ref_res.get("refund_transaction_id")
                            dep_pay.refund_amount = float(ref_res.get("amount", 0.0))
                            dep_pay.refund_reason = ref_res.get("reason")
                            dep_pay.refund_status = ref_res.get("refund_status")
                            if ref_res.get("refunded"):
                                dep_pay.status = PaymentStatus.REFUNDED
                                dep_pay.refunded_at = ref_res.get("refunded_at") or now_utc
                                reg.deposit_status = DepositPaymentStatus.REFUNDED
                            else:
                                dep_pay.status = PaymentStatus.REFUND_PENDING
                                reg.deposit_status = DepositPaymentStatus.REFUND_PENDING
                        except Exception as re_err:
                            logger.warning(f"Simulated refund failed for reg #{reg.id}: {re_err}")
                            dep_pay.status = PaymentStatus.REFUND_PENDING
                            dep_pay.refund_status = "FAILED"
                            reg.deposit_status = DepositPaymentStatus.REFUND_FAILED
                    elif not dep_pay:
                        reg.deposit_status = DepositPaymentStatus.REFUNDED

        # 2b. Mark confirmed non-participating PAID registrations as REFUND_PENDING for T+1 refund sweep
        bid_reg_ids = {b.registration_id for b in bids if b.registration_id is not None}
        non_part_res = await db.execute(
            select(UnifiedAuctionRegistration).where(
                UnifiedAuctionRegistration.auction_id == auction.id,
                UnifiedAuctionRegistration.deposit_status == DepositPaymentStatus.PAID,
            )
        )
        for reg in non_part_res.scalars().all():
            if reg.id not in bid_reg_ids:
                reg.deposit_status = DepositPaymentStatus.REFUND_PENDING
                if reg.payment_id:
                    dp_res = await db.execute(select(Payment).where(Payment.id == reg.payment_id))
                    dep_pay = dp_res.scalar_one_or_none()
                    if dep_pay and dep_pay.refund_status != "REFUNDED":
                        dep_pay.status = PaymentStatus.REFUND_PENDING
                        dep_pay.refund_status = "REFUND_PENDING"

        # 3. Calculate unallocated stock and record StockMovement release
        unallocated_stock = max(0, auction.total_qty - total_allocated)
        if unallocated_stock > 0:
            try:
                db.add(
                    StockMovement(
                        product_id=auction.product_id,
                        movement_type=MovementType.RELEASE,
                        quantity=unallocated_stock,
                        stock_before=0,
                        stock_after=0,
                        reference_id=None,
                        reference_type="auction",
                        hub_id=auction.hub_id,
                        user_id=None,
                        notes=f"Released {unallocated_stock} unallocated units on close of auction #{auction.id} (Allocated: {total_allocated}/{auction.total_qty})",
                    )
                )
            except Exception as e:
                logger.warning(f"Could not record StockMovement unallocated release on close: {e}")

        # 4. Record final allocation snapshot
        try:
            snapshot_allocations = [
                {
                    "bid_id": str(b.id),
                    "bidder_type": b.bidder_type.value,
                    "customer_id": b.customer_id,
                    "dealer_id": str(b.dealer_id) if b.dealer_id else None,
                    "bid_amount": float(b.bid_amount),
                    "bid_qty": b.bid_qty,
                    "allocated_qty": b.allocated_qty,
                    "is_winning": b.is_winning,
                }
                for b in bids
            ]
            final_snapshot = AuctionAllocationSnapshot(
                auction_id=auction.id,
                trigger_bid_id=None,
                trigger_event="AUCTION_CLOSED",
                total_available_qty=auction.total_qty,
                total_allocated_qty=total_allocated,
                allocation_data=snapshot_allocations,
                is_final=True,
            )
            db.add(final_snapshot)
        except Exception as e:
            logger.warning(f"Could not record final allocation snapshot: {e}")

        await db.commit()
        await db.refresh(auction)
        logger.info(
            f"Auction #{auction.id} closed. Total allocated: {total_allocated}/{auction.total_qty}. Unallocated released: {unallocated_stock}."
        )
        return auction

    @classmethod
    async def _authorize_winner_caller(
        cls,
        db: AsyncSession,
        winner: AuctionWinner,
        current_user: Any,
    ) -> None:
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        is_admin = not is_customer and current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        if is_admin:
            return
        if winner.bidder_type == BidderType.CUSTOMER:
            if not is_customer or winner.customer_id != current_user.id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this winning allocation")
        elif winner.bidder_type == BidderType.DEALER:
            dealer = await cls.get_dealer_for_user(current_user, db) if not is_customer else None
            if not dealer or winner.dealer_id != dealer.id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this winning allocation")

    @classmethod
    async def initiate_winner_balance_payment(
        cls,
        db: AsyncSession,
        winner_id: UUID,
        current_user: Any,
    ) -> Tuple[AuctionWinner, Optional[Payment]]:
        """
        Initiates a simulated balance payment intent for a winning bidder.
        Enforces 15-day deadline, prevents overpayment, and reuses pending intents idempotently.
        """
        w_res = await db.execute(
            select(AuctionWinner)
            .options(selectinload(AuctionWinner.auction), selectinload(AuctionWinner.registration))
            .where(AuctionWinner.id == winner_id)
            .with_for_update()
        )
        winner = w_res.scalar_one_or_none()
        if not winner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction winner record not found")

        await cls._authorize_winner_caller(db, winner, current_user)

        if winner.is_defaulted:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Winning allocation has defaulted")
        if winner.order_id is not None and winner.payment_status == WinnerPaymentStatus.PAID:
            p_res = await db.execute(
                select(Payment).where(Payment.auction_winner_id == winner.id, Payment.status == PaymentStatus.SUCCESS).order_by(Payment.id.desc())
            )
            return winner, p_res.scalar_one_or_none()

        now_utc = datetime.now(timezone.utc)
        if winner.balance_payment_deadline and ensure_utc(winner.balance_payment_deadline) < now_utc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Balance payment deadline has expired")

        # Ensure server-side GST breakdown is populated/synced on pending winner
        if winner.taxable_amount is None:
            fin = await cls.calculate_winner_financials(
                db=db,
                auction=winner.auction,
                winning_bid_price=winner.winning_bid_price,
                allocated_qty=winner.allocated_qty,
                reg=winner.registration,
            )
            winner.taxable_amount = fin["taxable_amount"]
            winner.gst_rate = fin["gst_rate"]
            winner.gst_amount = fin["gst_amount"]
            winner.cgst_amount = fin["cgst_amount"]
            winner.sgst_amount = fin["sgst_amount"]
            winner.igst_amount = fin["igst_amount"]
            winner.is_inter_state = fin["is_inter_state"]
            winner.total_payable = fin["total_payable"]
            winner.deposit_applied = fin["deposit_applied"]
            winner.balance_payable = fin["balance_payable"]

        outstanding = (Decimal(str(winner.balance_payable or 0)) - Decimal(str(winner.balance_paid or 0))).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if outstanding <= Decimal("0.00"):
            winner.payment_status = WinnerPaymentStatus.PAID
            winner.balance_paid = winner.balance_payable
            await db.commit()
            await cls.convert_winner_to_order(db, winner.id, current_user)
            await db.refresh(winner)
            return winner, None

        # Check for existing pending payment intent; only reuse if amount matches server-side outstanding
        existing_p = await db.execute(
            select(Payment)
            .where(
                Payment.auction_winner_id == winner.id,
                Payment.payment_purpose == "AUCTION_BALANCE",
                Payment.status == PaymentStatus.PENDING,
            )
            .order_by(Payment.id.desc())
        )
        pending_pay = existing_p.scalar_one_or_none()
        if pending_pay and Decimal(str(pending_pay.amount or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == outstanding:
            return winner, pending_pay
        if pending_pay:
            pending_pay.status = PaymentStatus.FAILED
            pending_pay.verification_status = "SUPERSEDED"
            pending_pay.failure_reason = "Superseded by updated server-side balance amount"

        provider = get_payment_provider()
        receipt_id = f"rcpt_bal_{str(winner.id)[:8]}"
        intent = await provider.create_payment_intent(
            amount_inr=outstanding,
            receipt=receipt_id,
            notes={"auction_id": str(winner.auction_id), "winner_id": str(winner.id)},
        )
        txn_id = f"AUC_BAL_{uuid.uuid4().hex[:12].upper()}"
        payment = Payment(
            order_id=None,
            payment_purpose="AUCTION_BALANCE",
            auction_registration_id=winner.registration_id,
            auction_winner_id=winner.id,
            amount=float(outstanding),
            payment_method=PaymentMethod.UPI,
            status=PaymentStatus.PENDING,
            verification_status="PENDING",
            transaction_id=txn_id,
            gateway_order_id=intent["id"],
            payment_gateway=intent["provider"],
            currency="INR",
        )
        db.add(payment)
        await db.commit()
        await db.refresh(payment)
        return winner, payment

    @classmethod
    async def verify_winner_balance_payment(
        cls,
        db: AsyncSession,
        winner_id: UUID,
        current_user: Any,
        payment_id: Optional[int] = None,
        gateway_order_id: Optional[str] = None,
        gateway_payment_id: Optional[str] = None,
        signature: Optional[str] = None,
        simulate_success: Optional[bool] = None,
    ) -> Tuple[AuctionWinner, Payment]:
        """
        Verifies simulated balance payment on the backend, updates Payment & AuctionWinner,
        and automatically triggers idempotent order, GST invoice, and shipment creation.
        """
        w_res = await db.execute(
            select(AuctionWinner)
            .options(selectinload(AuctionWinner.auction), selectinload(AuctionWinner.registration))
            .where(AuctionWinner.id == winner_id)
            .with_for_update()
        )
        winner = w_res.scalar_one_or_none()
        if not winner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction winner record not found")

        await cls._authorize_winner_caller(db, winner, current_user)

        if winner.is_defaulted:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Winning allocation has defaulted")

        # Idempotent return if already paid & converted
        if winner.payment_status == WinnerPaymentStatus.PAID and winner.order_id is not None:
            p_res = await db.execute(
                select(Payment).where(Payment.auction_winner_id == winner.id, Payment.status == PaymentStatus.SUCCESS).order_by(Payment.id.desc())
            )
            return winner, p_res.scalar_one_or_none()

        # Find payment record
        p_query = select(Payment).where(
            Payment.auction_winner_id == winner.id,
            Payment.payment_purpose == "AUCTION_BALANCE",
        )
        if payment_id:
            p_query = p_query.where(Payment.id == payment_id)
        elif gateway_order_id:
            p_query = p_query.where(Payment.gateway_order_id == gateway_order_id)
        p_res = await db.execute(p_query.order_by(Payment.id.desc()).with_for_update())
        payment = p_res.scalar_one_or_none()
        if not payment:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Balance payment intent not found")

        if payment.status == PaymentStatus.SUCCESS and winner.order_id is not None:
            return winner, payment

        provider = get_payment_provider()
        v_res = await provider.verify_payment(
            gateway_order_id=gateway_order_id or payment.gateway_order_id,
            gateway_payment_id=gateway_payment_id,
            signature=signature,
            simulate_success=simulate_success,
        )
        if not v_res.get("verified"):
            payment.status = PaymentStatus.FAILED
            payment.verification_status = "FAILED"
            payment.failure_reason = v_res.get("failure_reason") or "Simulated payment failed"
            await db.commit()
            await db.refresh(payment)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=payment.failure_reason)

        now_utc = datetime.now(timezone.utc)
        payment.status = PaymentStatus.SUCCESS
        payment.verification_status = "VERIFIED"
        payment.completed_at = now_utc
        payment.failure_reason = None

        winner.payment_status = WinnerPaymentStatus.PAID
        winner.balance_paid = winner.balance_payable

        await db.flush()
        # Automatically convert to Order + Invoice + Shipment
        winner = await cls.convert_winner_to_order(db, winner.id, current_user, payment=payment)
        await db.refresh(payment)
        return winner, payment

    @classmethod
    async def convert_winner_to_order(
        cls,
        db: AsyncSession,
        winner_id: UUID,
        current_user: Any,
        order_id: Optional[int] = None,
        payment: Optional[Payment] = None,
    ) -> AuctionWinner:
        """
        Converts a verified paid winner allocation into a formal Order, OrderInvoice, and Shipment.
        Deducts physical stock from seller ProductInventory atomically.
        Type A dealer inventory is NOT credited here; it is credited upon confirmed warehouse receipt.
        """
        w_res = await db.execute(
            select(AuctionWinner)
            .options(
                selectinload(AuctionWinner.auction).selectinload(Auction.product),
                selectinload(AuctionWinner.bid),
                selectinload(AuctionWinner.registration).selectinload(UnifiedAuctionRegistration.delivery_hub),
                selectinload(AuctionWinner.registration).selectinload(UnifiedAuctionRegistration.delivery_address).selectinload(Address.state_rel),
            )
            .where(AuctionWinner.id == winner_id)
            .with_for_update()
        )
        winner = w_res.scalar_one_or_none()
        if not winner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction winner record not found")

        await cls._authorize_winner_caller(db, winner, current_user)

        if winner.is_defaulted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot convert defaulted winner allocation to an order",
            )
        if winner.order_id is not None:
            return winner

        # Security Gate: Enforce verified balance payment before order conversion
        if Decimal(str(winner.balance_payable or 0)) > Decimal("0.00") and winner.payment_status != WinnerPaymentStatus.PAID:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Balance payment must be completed and verified before order creation",
            )

        auction = winner.auction
        reg = winner.registration

        # Deduct physical inventory at seller hub
        hub_id = auction.hub_id
        if hub_id is not None:
            inv_res = await db.execute(
                select(ProductInventory)
                .where(
                    ProductInventory.product_id == auction.product_id,
                    ProductInventory.hub_id == hub_id,
                )
                .with_for_update()
            )
        else:
            inv_res = await db.execute(
                select(ProductInventory)
                .where(ProductInventory.product_id == auction.product_id)
                .with_for_update()
            )
        inventories = inv_res.scalars().all()
        rem_to_deduct = winner.allocated_qty
        stock_before = sum(inv.stock for inv in inventories)

        for inv in inventories:
            if rem_to_deduct <= 0:
                break
            deduct = min(inv.stock, rem_to_deduct)
            inv.stock -= deduct
            rem_to_deduct -= deduct

        stock_after = sum(inv.stock for inv in inventories)

        # Use authoritative GST-exclusive auction financial breakdown (never back-calculate with is_inclusive=True)
        fin = await cls.calculate_winner_financials(
            db=db,
            auction=auction,
            winning_bid_price=winner.winning_bid_price,
            allocated_qty=winner.allocated_qty,
            reg=reg,
        )
        if winner.taxable_amount is None:
            winner.taxable_amount = fin["taxable_amount"]
            winner.gst_rate = fin["gst_rate"]
            winner.gst_amount = fin["gst_amount"]
            winner.cgst_amount = fin["cgst_amount"]
            winner.sgst_amount = fin["sgst_amount"]
            winner.igst_amount = fin["igst_amount"]
            winner.is_inter_state = fin["is_inter_state"]
            winner.total_payable = fin["total_payable"]
            winner.deposit_applied = fin["deposit_applied"]
            winner.balance_payable = fin["balance_payable"]

        buyer_state = fin["buyer_state"]
        tax_info = {
            "taxable_amount": float(winner.taxable_amount),
            "total_tax": float(winner.gst_amount),
            "cgst_rate": float(fin["cgst_rate"]),
            "sgst_rate": float(fin["sgst_rate"]),
            "igst_rate": float(fin["igst_rate"]),
            "cgst_amount": float(winner.cgst_amount),
            "sgst_amount": float(winner.sgst_amount),
            "igst_amount": float(winner.igst_amount),
            "is_inter_state": bool(winner.is_inter_state),
        }

        if order_id is None:
            shipping_addr_id = (
                reg.delivery_address_id
                if (reg and auction.auction_type == AuctionType.DEALER_TO_CUSTOMER)
                else None
            )
            dest_hub_id = (
                reg.delivery_hub_id
                if (reg and auction.auction_type == AuctionType.PARTNER_TO_DEALER)
                else None
            )
            notes_parts = [f"Auction #{auction.id} ({auction.auction_type.value})"]
            if reg and reg.bid_for:
                notes_parts.append(f"Intent: {reg.bid_for.value}")
            if reg and reg.company_name:
                notes_parts.append(f"Company: {reg.company_name}")
            if reg and reg.gst_number:
                notes_parts.append(f"GSTIN: {reg.gst_number}")

            order = Order(
                customer_id=winner.customer_id,
                buyer_dealer_id=winner.dealer_id,
                shipping_address_id=shipping_addr_id,
                billing_address_id=shipping_addr_id,
                subtotal=float(winner.total_payable),
                total_amount=float(winner.balance_payable),
                deposit_applied=float(winner.deposit_applied),
                tax_amount=tax_info["total_tax"],
                cgst_amount=tax_info["cgst_amount"],
                sgst_amount=tax_info["sgst_amount"],
                igst_amount=tax_info["igst_amount"],
                supply_state=buyer_state,
                is_inter_state=tax_info["is_inter_state"],
                status=OrderStatus.CONFIRMED,
                payment_method=payment.payment_gateway if payment else "SimulatedPay",
                is_auction_order=True,
                auction_id=auction.id,
                auction_winner_id=winner.id,
                partner_id=auction.partner_id if auction.auction_type == AuctionType.PARTNER_TO_DEALER else None,
                delivery_hub_id=dest_hub_id,
                notes=" | ".join(notes_parts),
            )
            db.add(order)
            await db.flush()
            formal_order_id = order.id
            order.order_number = f"ORD-AUC-{formal_order_id}"
        else:
            formal_order_id = order_id
            o_res = await db.execute(select(Order).where(Order.id == formal_order_id))
            order = o_res.scalar_one()

        if payment and not payment.order_id:
            payment.order_id = formal_order_id

        item_hub_id = (
            reg.delivery_hub_id
            if (reg and auction.auction_type == AuctionType.PARTNER_TO_DEALER)
            else hub_id
        )

        order_item = OrderItem(
            order_id=formal_order_id,
            product_id=auction.product_id,
            quantity=winner.allocated_qty,
            price=float(winner.winning_bid_price),
            tax_amount=tax_info["total_tax"],
            cgst_rate=tax_info["cgst_rate"],
            sgst_rate=tax_info["sgst_rate"],
            igst_rate=tax_info["igst_rate"],
            cgst_amount=tax_info["cgst_amount"],
            sgst_amount=tax_info["sgst_amount"],
            igst_amount=tax_info["igst_amount"],
            hsn_code=getattr(auction.product, "hsn_code", None),
            hub_id=item_hub_id,
            status="confirmed",
            payment_status="paid",
            accepted_at=datetime.now(timezone.utc),
        )
        db.add(order_item)
        await db.flush()

        # Invoice is NOT generated during payment/order creation; it is generated when seller marks order PACKED.

        # Record physical deduction at source hub in StockMovement
        db.add(
            StockMovement(
                product_id=auction.product_id,
                movement_type=MovementType.PURCHASE,
                quantity=-winner.allocated_qty,
                stock_before=stock_before,
                stock_after=stock_after,
                reference_id=formal_order_id,
                reference_type="auction_winner_order",
                hub_id=hub_id,
                user_id=winner.customer_id if winner.customer_id else None,
                notes=f"Physical stock deducted for converted auction winner order #{formal_order_id} (Winner #{winner.id})",
            )
        )

        # Automatically create Shipment in PENDING_FULFILLMENT state
        created_shipment = await ShipmentService.create_shipment_for_order(
            db=db,
            order=order,
            order_item=order_item,
            seller_type="PARTNER" if auction.auction_type == AuctionType.PARTNER_TO_DEALER else "DEALER",
            partner_id=auction.partner_id if auction.auction_type == AuctionType.PARTNER_TO_DEALER else None,
            dealer_id=auction.dealer_id if auction.auction_type == AuctionType.DEALER_TO_CUSTOMER else None,
            destination_hub_id=reg.delivery_hub_id if (reg and auction.auction_type == AuctionType.PARTNER_TO_DEALER) else None,
        )

        # Note: Type A settlement is NA per workbook (partner receives dealer order payment directly)

        winner.order_id = formal_order_id
        winner.payment_status = WinnerPaymentStatus.PAID
        winner.balance_paid = winner.balance_payable
        if winner.bid:
            winner.bid.order_id = formal_order_id

        # Send post-win & order notifications
        try:
            buyer_user_id = reg.bidder_user_id if reg and winner.bidder_type == BidderType.DEALER else None
            await AppNotificationService.create_notification(
                db=db,
                user_id=buyer_user_id,
                customer_id=winner.customer_id,
                type=NotificationType.ORDER_CONFIRMED,
                title=f"Order Confirmed: {order.order_number}",
                message=f"Your auction payment is verified and order {order.order_number} is confirmed. GST invoice will be generated once packed.",
                data={"order_id": formal_order_id, "order_number": order.order_number},
            )
            if auction.creator_id:
                await AppNotificationService.create_notification(
                    db=db,
                    user_id=auction.creator_id,
                    type=(
                        NotificationType.NEW_DEALER_ORDER
                        if auction.auction_type == AuctionType.PARTNER_TO_DEALER
                        else NotificationType.NEW_CUSTOMER_ORDER
                    ),
                    title=f"New Auction Order: {order.order_number}",
                    message=f"Winner completed payment for {winner.allocated_qty} units. Order {order.order_number} is awaiting fulfillment.",
                    data={"order_id": formal_order_id, "order_number": order.order_number, "auction_id": str(auction.id)},
                )
        except Exception as ne:
            logger.warning(f"Could not send order confirmation notifications: {ne}")

        await db.commit()
        await db.refresh(winner)
        logger.info(
            f"Winner #{winner.id} converted to order #{formal_order_id} with PENDING_FULFILLMENT shipment (invoice deferred until PACKED)."
        )
        return winner

    @classmethod
    async def build_auction_line_items_snapshot(
        cls,
        db: AsyncSession,
        order: Order,
        winner: Optional[AuctionWinner],
        fin: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Builds immutable, transaction-specific product description snapshots for every
        distinct OrderItem on an auction order. Never uses generic placeholders or invents
        missing fields.
        """
        from models.product import Brand

        items_res = await db.execute(
            select(OrderItem)
            .options(selectinload(OrderItem.product).selectinload(Product.brand))
            .where(OrderItem.order_id == order.id)
            .order_by(OrderItem.id.asc())
        )
        items = items_res.scalars().all()
        snapshots: List[Dict[str, Any]] = []

        for item in items:
            prod = item.product
            prod_name = prod.name if (prod and prod.name) else f"SKU {prod.sku}" if (prod and getattr(prod, "sku", None)) else f"Product #{item.product_id}"
            sku = getattr(prod, "sku", None) if prod else None
            brand_name = prod.brand.name if (prod and getattr(prod, "brand", None) and prod.brand.name) else None

            attrs: Dict[str, Any] = {}
            if prod and isinstance(getattr(prod, "attributes", None), dict):
                attrs.update(prod.attributes)
            if isinstance(getattr(item, "variant_attributes", None), dict):
                attrs.update(item.variant_attributes)

            attrs_lower = {str(k).strip().lower(): v for k, v in attrs.items()}

            model_parts = []
            for mk in ("model", "model_number", "variant", "edition", "series", "color", "colour"):
                if attrs_lower.get(mk):
                    model_parts.append(str(attrs_lower[mk]).strip())
            if getattr(item, "size", None):
                model_parts.append(f"Size {item.size}")
            elif attrs_lower.get("size"):
                model_parts.append(f"Size {attrs_lower['size']}")
            model_or_variant = " / ".join(dict.fromkeys(p for p in model_parts if p)) or None

            condition_or_grade = None
            for ck in ("condition", "grade", "product_condition", "quality_grade"):
                if attrs_lower.get(ck):
                    condition_or_grade = str(attrs_lower[ck]).strip()
                    break

            unit_val = None
            for uk in ("unit", "unit_of_measurement", "uom"):
                if attrs_lower.get(uk):
                    unit_val = str(attrs_lower[uk]).strip()
                    break
            if not unit_val and prod and getattr(prod, "unit", None):
                unit_val = str(prod.unit).strip()

            spec_keys_skip = {
                "model", "model_number", "variant", "edition", "series", "color", "colour",
                "size", "condition", "grade", "product_condition", "quality_grade",
                "unit", "unit_of_measurement", "uom",
            }
            spec_items = []
            for k, v in attrs.items():
                if k.lower() in spec_keys_skip or v is None or str(v).strip() == "":
                    continue
                label = str(k).replace("_", " ").strip().title()
                spec_items.append(f"{label}: {str(v).strip()}")
                if len(spec_items) >= 6:
                    break
            specs_str = ", ".join(spec_items) if spec_items else None

            hsn = getattr(item, "hsn_code", None) or (getattr(prod, "hsn_code", None) if prod else None)
            qty = int(item.quantity or 0)
            unit_price = float(item.price or 0.0)
            taxable_line = round(unit_price * qty, 2)
            cgst_r = float(getattr(item, "cgst_rate", 0.0) or 0.0)
            sgst_r = float(getattr(item, "sgst_rate", 0.0) or 0.0)
            igst_r = float(getattr(item, "igst_rate", 0.0) or 0.0)
            is_inter = bool(getattr(order, "is_inter_state", False)) or (igst_r > 0 and (cgst_r + sgst_r) == 0)
            gst_r = igst_r if is_inter else (cgst_r + sgst_r)
            cgst_a = float(getattr(item, "cgst_amount", 0.0) or 0.0)
            sgst_a = float(getattr(item, "sgst_amount", 0.0) or 0.0)
            igst_a = float(getattr(item, "igst_amount", 0.0) or 0.0)
            tax_a = float(getattr(item, "tax_amount", 0.0) or 0.0)
            if len(items) == 1 and fin:
                taxable_line = float(winner.taxable_amount) if (winner and winner.taxable_amount is not None) else float(fin["taxable_amount"])
                gst_r = float(winner.gst_rate) if (winner and winner.gst_rate is not None) else float(fin["gst_rate"])
                cgst_a = float(winner.cgst_amount) if (winner and winner.cgst_amount is not None) else float(fin["cgst_amount"])
                sgst_a = float(winner.sgst_amount) if (winner and winner.sgst_amount is not None) else float(fin["sgst_amount"])
                igst_a = float(winner.igst_amount) if (winner and winner.igst_amount is not None) else float(fin["igst_amount"])
                tax_a = float(winner.gst_amount) if (winner and winner.gst_amount is not None) else float(fin["gst_amount"])
            line_total = round(taxable_line + tax_a, 2)

            meta_bits = []
            if sku:
                meta_bits.append(f"SKU: {sku}")
            if model_or_variant:
                meta_bits.append(f"Variant/Model: {model_or_variant}")
            if condition_or_grade:
                meta_bits.append(f"Condition: {condition_or_grade}")
            if unit_val:
                meta_bits.append(f"Unit: {unit_val}")

            desc_lines = [f"{prod_name}" + (f" – {brand_name}" if brand_name else "")]
            if meta_bits:
                desc_lines.append(" | ".join(meta_bits))
            if specs_str:
                desc_lines.append(f"Specs: {specs_str}")
            elif prod and getattr(prod, "description", None) and str(prod.description).strip():
                short_desc = str(prod.description).strip()
                if len(short_desc) > 120:
                    short_desc = short_desc[:117] + "..."
                desc_lines.append(short_desc)

            snapshots.append({
                "order_item_id": item.id,
                "product_id": str(item.product_id),
                "product_name": prod_name,
                "sku": sku,
                "brand_name": brand_name,
                "model_or_variant": model_or_variant,
                "specs": specs_str,
                "condition_or_grade": condition_or_grade,
                "unit": unit_val,
                "hsn_code": hsn,
                "description_text": "\n".join(desc_lines),
                "quantity": qty,
                "unit_price": unit_price,
                "taxable_amount": taxable_line,
                "gst_rate": gst_r,
                "cgst_rate": cgst_r,
                "sgst_rate": sgst_r,
                "igst_rate": igst_r,
                "cgst_amount": cgst_a,
                "sgst_amount": sgst_a,
                "igst_amount": igst_a,
                "tax_amount": tax_a,
                "line_total": line_total,
                "is_inter_state": is_inter,
            })

        return snapshots

    @classmethod
    async def ensure_auction_order_invoice(
        cls,
        db: AsyncSession,
        order: Order,
    ) -> OrderInvoice:
        """
        Idempotently generates the GST OrderInvoice for an auction order when the seller
        explicitly marks the order/shipment as PACKED. Never duplicates an existing invoice
        and excludes marketplace/shipping fees.
        """
        existing_res = await db.execute(
            select(OrderInvoice).where(OrderInvoice.order_id == order.id).order_by(OrderInvoice.id.asc())
        )
        existing_inv = existing_res.scalars().first()
        if existing_inv:
            if not order.tax_invoice_no:
                order.tax_invoice_no = existing_inv.invoice_number
            return existing_inv

        winner = None
        if getattr(order, "auction_winner_id", None):
            w_res = await db.execute(
                select(AuctionWinner)
                .options(selectinload(AuctionWinner.auction), selectinload(AuctionWinner.registration))
                .where(AuctionWinner.id == order.auction_winner_id)
            )
            winner = w_res.scalar_one_or_none()
        if not winner:
            w_res = await db.execute(
                select(AuctionWinner)
                .options(selectinload(AuctionWinner.auction), selectinload(AuctionWinner.registration))
                .where(AuctionWinner.order_id == order.id)
            )
            winner = w_res.scalar_one_or_none()

        auction = winner.auction if winner else None
        if not auction and getattr(order, "auction_id", None):
            auction = await db.get(Auction, order.auction_id)

        fin = None
        if winner and auction:
            fin = await cls.calculate_winner_financials(
                db=db,
                auction=auction,
                winning_bid_price=winner.winning_bid_price,
                allocated_qty=winner.allocated_qty,
                reg=winner.registration,
            )
            taxable_amt = float(winner.taxable_amount) if winner.taxable_amount is not None else float(fin["taxable_amount"])
            cgst_amt = float(winner.cgst_amount) if winner.cgst_amount is not None else float(fin["cgst_amount"])
            sgst_amt = float(winner.sgst_amount) if winner.sgst_amount is not None else float(fin["sgst_amount"])
            igst_amt = float(winner.igst_amount) if winner.igst_amount is not None else float(fin["igst_amount"])
            total_tax_amt = float(winner.gst_amount) if winner.gst_amount is not None else float(fin["gst_amount"])
            total_amt = float(winner.total_payable) if winner.total_payable is not None else float(fin["total_payable"])
            dealer_id_val = auction.dealer_id if auction.auction_type == AuctionType.DEALER_TO_CUSTOMER else None
            partner_id_val = auction.partner_id if auction.auction_type == AuctionType.PARTNER_TO_DEALER else None
        else:
            taxable_amt = float(getattr(order, "subtotal", 0.0) or 0.0)
            cgst_amt = float(getattr(order, "cgst_amount", 0.0) or 0.0)
            sgst_amt = float(getattr(order, "sgst_amount", 0.0) or 0.0)
            igst_amt = float(getattr(order, "igst_amount", 0.0) or 0.0)
            total_tax_amt = float(getattr(order, "tax_amount", 0.0) or 0.0)
            total_amt = taxable_amt
            dealer_id_val = None
            partner_id_val = getattr(order, "partner_id", None)

        line_items_snapshot = await cls.build_auction_line_items_snapshot(db, order, winner, fin)

        from services.tax_service import TaxService
        inv_num = await TaxService.generate_tax_invoice_number(db)
        order.tax_invoice_no = inv_num
        invoice = OrderInvoice(
            order_id=order.id,
            dealer_id=dealer_id_val,
            partner_id=partner_id_val,
            invoice_number=inv_num,
            taxable_amount=taxable_amt,
            cgst_amount=cgst_amt,
            sgst_amount=sgst_amt,
            igst_amount=igst_amt,
            total_tax=total_tax_amt,
            tax_amount=total_tax_amt,
            total_amount=total_amt,
            is_reverse_charge=False,
            line_items_snapshot=line_items_snapshot,
        )
        db.add(invoice)
        await db.flush()
        return invoice

    @classmethod
    async def handle_winner_default(
        cls,
        db: AsyncSession,
        winner_id: UUID,
        current_user: Any,
    ) -> AuctionWinner:
        """
        Marks a winner as defaulted when balance payment deadline expires without payment.
        Forfeits deposit and releases the winner's reserved allocated quantity back to retail stock.
        """
        w_res = await db.execute(
            select(AuctionWinner)
            .options(
                selectinload(AuctionWinner.auction),
                selectinload(AuctionWinner.registration),
            )
            .where(AuctionWinner.id == winner_id)
            .with_for_update()
        )
        winner = w_res.scalar_one_or_none()
        if not winner:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction winner record not found")

        if winner.is_defaulted:
            return winner
        if winner.payment_status == WinnerPaymentStatus.PAID or winner.order_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot default a winner whose payment is already completed",
            )

        now_utc = datetime.now(timezone.utc)
        if winner.balance_payment_deadline and ensure_utc(winner.balance_payment_deadline) >= now_utc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot mark winner as defaulted before the balance payment deadline expires",
            )
        has_paid_dep = bool(
            winner.auction
            and winner.auction.deposit_enabled
            and winner.registration
            and winner.registration.deposit_status == DepositPaymentStatus.PAID
            and Decimal(str(winner.registration.total_deposit_paid or 0)) > Decimal("0.00")
        )
        winner.is_defaulted = True
        winner.deposit_forfeited = has_paid_dep
        winner.payment_status = WinnerPaymentStatus.DEFAULTED
        winner.defaulted_at = now_utc

        if has_paid_dep and winner.registration:
            winner.registration.deposit_status = DepositPaymentStatus.FORFEITED

        # Record stock release audit
        auction = winner.auction
        db.add(
            StockMovement(
                product_id=auction.product_id,
                movement_type=MovementType.RELEASE,
                quantity=winner.allocated_qty,
                stock_before=0,
                stock_after=0,
                reference_id=None,
                reference_type="auction_winner_default",
                hub_id=auction.hub_id,
                user_id=None,
                notes=f"Released {winner.allocated_qty} units due to default on auction winner #{winner.id}",
            )
        )

        await db.commit()
        await db.refresh(winner)

        if has_paid_dep:
            try:
                await cls.ensure_forfeiture_receipt(db, winner)
                await db.commit()
            except Exception as fe:
                await db.rollback()
                logger.warning(f"Forfeiture persisted for winner #{winner.id}, receipt generation deferred: {fe}")

        logger.info(f"Winner #{winner.id} marked DEFAULTED. {winner.allocated_qty} units released back to retail stock.")
        return winner

    @classmethod
    async def ensure_forfeiture_receipt(
        cls,
        db: AsyncSession,
        winner: AuctionWinner,
    ) -> Optional[AuctionForfeitureReceipt]:
        """
        Idempotently creates the Auction Deposit Forfeiture Receipt ONLY when:
        - winner is officially DEFAULTED and deposit_forfeited is True
        - winner has no converted paid order
        - registration has deposit_status == FORFEITED and total_deposit_paid > 0
        """
        if (
            not winner.is_defaulted
            or not winner.deposit_forfeited
            or winner.payment_status != WinnerPaymentStatus.DEFAULTED
            or winner.order_id is not None
        ):
            return None

        auction_obj = winner.auction or await db.get(Auction, winner.auction_id)
        if auction_obj and not bool(auction_obj.deposit_enabled):
            return None

        reg = winner.registration
        if not reg and winner.registration_id:
            reg = await db.get(UnifiedAuctionRegistration, winner.registration_id)
        if not reg or reg.deposit_status != DepositPaymentStatus.FORFEITED:
            return None

        deposit_paid = Decimal(str(reg.total_deposit_paid or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if deposit_paid <= Decimal("0.00"):
            return None

        existing_res = await db.execute(
            select(AuctionForfeitureReceipt).where(AuctionForfeitureReceipt.winner_id == winner.id)
        )
        existing = existing_res.scalar_one_or_none()
        if existing:
            return existing

        auction = winner.auction
        if not auction and winner.auction_id:
            auction = await db.get(Auction, winner.auction_id)

        dep_payment = None
        if reg.payment_id:
            dep_payment = await db.get(Payment, reg.payment_id)

        winner_name = None
        winner_identifier = None
        if winner.bidder_type == BidderType.DEALER and winner.dealer_id:
            d_obj = await db.get(Dealer, winner.dealer_id)
            if d_obj:
                winner_name = d_obj.business_name
                winner_identifier = d_obj.gst_number or None
                if not winner_identifier and d_obj.user_id:
                    u_obj = await db.get(User, d_obj.user_id)
                    if u_obj:
                        winner_identifier = u_obj.email
        elif winner.customer_id:
            c_obj = await db.get(CustomerUser, winner.customer_id)
            if c_obj:
                winner_name = c_obj.full_name
                winner_identifier = c_obj.email or c_obj.phone

        year = (winner.defaulted_at or datetime.now(timezone.utc)).year
        prefix = f"FORF-{year}-"
        max_res = await db.execute(
            select(func.max(AuctionForfeitureReceipt.receipt_number)).where(
                AuctionForfeitureReceipt.receipt_number.like(f"{prefix}%")
            )
        )
        last_num = max_res.scalar_one_or_none()
        next_seq = 1
        if last_num and last_num.startswith(prefix):
            try:
                next_seq = int(last_num.replace(prefix, "")) + 1
            except ValueError:
                next_seq = 1
        receipt_num = f"{prefix}{next_seq:06d}"

        outstanding_unpaid = max(
            Decimal("0.00"),
            Decimal(str(winner.balance_payable or 0)) - Decimal(str(winner.balance_paid or 0)),
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        receipt = AuctionForfeitureReceipt(
            receipt_number=receipt_num,
            winner_id=winner.id,
            auction_id=winner.auction_id,
            registration_id=reg.id,
            deposit_payment_id=dep_payment.id if dep_payment else None,
            deposit_transaction_id=dep_payment.transaction_id if dep_payment else None,
            deposit_payment_date=(dep_payment.completed_at or dep_payment.created_at) if dep_payment else None,
            deposit_amount_received=deposit_paid,
            outstanding_balance_unpaid=outstanding_unpaid,
            balance_payment_deadline=winner.balance_payment_deadline,
            defaulted_at=winner.defaulted_at or datetime.now(timezone.utc),
            forfeited_amount=deposit_paid,
            forfeiture_status="FORFEITED",
            winner_name=winner_name,
            winner_identifier=winner_identifier,
            auction_title=auction.title if auction else None,
        )
        db.add(receipt)
        await db.flush()
        return receipt

    @classmethod
    async def forfeit_deposit_on_delivery_failure(
        cls,
        db: AsyncSession,
        order_id: int,
        reason: Optional[str] = None,
    ) -> Optional[AuctionWinner]:
        """Forfeits the winner's deposit when an auction shipment is rejected or undeliverable."""
        w_res = await db.execute(
            select(AuctionWinner)
            .options(selectinload(AuctionWinner.registration))
            .where(AuctionWinner.order_id == order_id)
        )
        winner = w_res.scalar_one_or_none()
        if not winner or winner.deposit_forfeited:
            return winner
        winner.deposit_forfeited = True
        winner.is_defaulted = True
        winner.defaulted_at = datetime.now(timezone.utc)
        if winner.registration:
            winner.registration.deposit_status = DepositPaymentStatus.FORFEITED
        logger.info(f"Forfeited auction deposit for order #{order_id} (winner #{winner.id}): {reason}")
        return winner

    @classmethod
    async def get_creator_auction_results(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
    ) -> CreatorAuctionResultResponse:
        """
        Returns complete winner/bidder results for an auction:
        - Bidder Name, Type, Bid For, Delivery Location, Requested Qty, Winning Qty,
          Winning Bid Amount, Total Payable, Payment Status, Deposit Refund Status, Delivery Status.
        Restricted to Creator or Admin.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # Creator access control
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        is_admin = not is_customer and current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(current_user, db) if not is_customer else None

        is_creator = False
        if is_admin:
            is_creator = (auction.auction_type == AuctionType.PARTNER_TO_DEALER)
        elif not is_customer:
            if auction.creator_role == "PARTNER" and getattr(current_user, "partner_id", None) == auction.partner_id:
                is_creator = (auction.auction_type == AuctionType.PARTNER_TO_DEALER)
            elif auction.creator_role == "DEALER" and dealer and auction.dealer_id == dealer.id:
                is_creator = (auction.auction_type == AuctionType.DEALER_TO_CUSTOMER)
            elif auction.creator_id == current_user.id:
                if dealer and auction.auction_type == AuctionType.DEALER_TO_CUSTOMER:
                    is_creator = True
                elif not dealer and auction.auction_type == AuctionType.PARTNER_TO_DEALER:
                    is_creator = True

        if not is_creator:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to view results for this auction",
            )

        # Fetch registrations
        reg_res = await db.execute(
            select(UnifiedAuctionRegistration)
            .options(
                joinedload(UnifiedAuctionRegistration.customer),
                joinedload(UnifiedAuctionRegistration.dealer),
                joinedload(UnifiedAuctionRegistration.delivery_address),
                joinedload(UnifiedAuctionRegistration.delivery_hub),
            )
            .where(UnifiedAuctionRegistration.auction_id == auction.id)
            .order_by(UnifiedAuctionRegistration.created_at.asc())
        )
        registrations = reg_res.scalars().all()

        # Fetch winners
        win_res = await db.execute(
            select(AuctionWinner)
            .where(AuctionWinner.auction_id == auction.id)
        )
        winners_map = {w.registration_id: w for w in win_res.scalars().all()}

        # Fetch active bids
        bids_res = await db.execute(
            select(UnifiedAuctionBid)
            .where(UnifiedAuctionBid.auction_id == auction.id, UnifiedAuctionBid.is_active == True)
        )
        active_bids_map = {b.registration_id: b for b in bids_res.scalars().all()}

        total_allocated = 0
        result_items = []

        for reg in registrations:
            winner = winners_map.get(reg.id)
            active_bid = active_bids_map.get(reg.id)

            # Bidder display name
            if reg.bidder_type == BidderType.DEALER:
                bidder_name = reg.dealer.business_name if reg.dealer else "Dealer"
            else:
                cust_name = reg.customer.full_name if reg.customer and reg.customer.full_name else "Customer"
                bidder_name = cls.mask_customer_name(cust_name)

            # Delivery location
            if reg.bidder_type == BidderType.DEALER and reg.delivery_hub:
                delivery_loc = f"{reg.delivery_hub.name}, {reg.delivery_hub.city or ''}"
            elif reg.delivery_address:
                addr = reg.delivery_address
                delivery_loc = f"{addr.city}, {addr.pincode}"
            else:
                delivery_loc = "N/A"

            is_win = False
            winning_qty = 0
            winning_price = 0.0
            total_pay = 0.0
            dep_app = 0.0
            bal_pay = 0.0
            pay_status = "NA"
            refund_status = "No refund"
            delivery_status = "NA"
            order_id = None
            winner_id = None

            if winner:
                is_win = True
                winner_id = winner.id
                winning_qty = winner.allocated_qty
                winning_price = float(winner.winning_bid_price)
                total_pay = float(winner.total_payable)
                dep_app = float(winner.deposit_applied)
                bal_pay = float(winner.balance_payable)
                order_id = winner.order_id
                total_allocated += winning_qty

                if winner.is_defaulted:
                    pay_status = "Unpaid"
                    refund_status = "Forfeited"
                    delivery_status = "NA"
                elif winner.order_id:
                    pay_status = "Paid"
                    refund_status = "No refund"
                    delivery_status = "Delivered" if winner.payment_status == WinnerPaymentStatus.PAID else "Pending"
                elif winner.payment_status == WinnerPaymentStatus.PAID:
                    pay_status = "Paid"
                    delivery_status = "Pending"
                else:
                    pay_status = "Pending"
                    delivery_status = "Pending"
            elif active_bid and active_bid.is_winning and active_bid.allocated_qty > 0:
                is_win = True
                winning_qty = active_bid.allocated_qty
                winning_price = float(active_bid.bid_amount)
                total_pay = round(winning_qty * winning_price, 2)
                dep_app = float(reg.total_deposit_paid or 0.0)
                bal_pay = max(0.0, round(total_pay - dep_app, 2))
                pay_status = "Pending"
                delivery_status = "Pending"
                total_allocated += winning_qty
            else:
                is_win = False
                if auction.status == AuctionStatus.CANCELLED:
                    refund_status = "Successful" if reg.deposit_status == DepositPaymentStatus.PAID else "No refund"
                elif reg.deposit_status == DepositPaymentStatus.PAID:
                    refund_status = "Pending" if auction.status == AuctionStatus.CLOSED else "No refund"
                else:
                    refund_status = "No refund"

            result_items.append(
                CreatorAuctionResultItem(
                    bidder_name=bidder_name,
                    bidder_type=reg.bidder_type.value,
                    bid_for=reg.bid_for.value if reg.bid_for else None,
                    company_name=reg.company_name,
                    gst_number=reg.gst_number,
                    delivery_location=delivery_loc,
                    requested_qty=reg.requested_qty,
                    winning_qty=winning_qty,
                    winning_bid_amount=winning_price,
                    total_payable=total_pay,
                    deposit_applied=dep_app,
                    balance_payable=bal_pay,
                    payment_status=pay_status,
                    deposit_refund_status=refund_status,
                    delivery_status=delivery_status,
                    order_id=order_id,
                    winner_id=winner_id,
                    is_winner=is_win,
                )
            )

        unallocated = max(0, auction.total_qty - total_allocated)
        return CreatorAuctionResultResponse(
            auction_id=auction.id,
            auction_title=auction.title,
            status=AuctionStatusEnum(auction.status.value),
            total_qty=auction.total_qty,
            total_allocated_qty=total_allocated,
            unallocated_qty=unallocated,
            results=result_items,
        )

    # =========================================================================
    # PHASE 3: REGISTRATION & DEPOSIT PAYMENT IMPLEMENTATION
    # =========================================================================

    @classmethod
    async def resolve_state_name(cls, db: AsyncSession, state_id: Optional[int], fallback_name: Optional[str] = None) -> Optional[str]:
        if fallback_name:
            return fallback_name
        if not state_id:
            return None
        res = await db.execute(select(State.name).where(State.id == state_id))
        return res.scalar_one_or_none()

    @classmethod
    async def resolve_auction_seller_state(cls, db: AsyncSession, auction: Auction) -> Optional[str]:
        if auction.hub_id:
            res = await db.execute(select(DeliveryHub).where(DeliveryHub.id == auction.hub_id))
            hub = res.scalar_one_or_none()
            if hub and hub.state:
                return hub.state
            if hub and hub.state_id:
                sname = await cls.resolve_state_name(db, hub.state_id)
                if sname:
                    return sname

        if auction.auction_type == AuctionType.PARTNER_TO_DEALER and auction.partner_id:
            res = await db.execute(select(Partner.state).where(Partner.id == auction.partner_id))
            p_state = res.scalar_one_or_none()
            if p_state and p_state.strip():
                return p_state
            return "Karnataka"

        if auction.auction_type == AuctionType.DEALER_TO_CUSTOMER and auction.dealer_id:
            res = await db.execute(select(Dealer).where(Dealer.id == auction.dealer_id))
            dealer = res.scalar_one_or_none()
            if dealer and dealer.state_id:
                sname = await cls.resolve_state_name(db, dealer.state_id)
                if sname:
                    return sname

        return "Karnataka"

    @classmethod
    async def calculate_winner_financials(
        cls,
        db: AsyncSession,
        auction: Auction,
        winning_bid_price: Any,
        allocated_qty: int,
        reg: Optional[UnifiedAuctionRegistration] = None,
    ) -> Dict[str, Any]:
        """
        Authoritative single source of truth for auction winner GST, total payable,
        deposit application, and remaining balance payable (Type A & Type B).

        Formula:
          taxable_amount = round(winning_bid_price * allocated_qty, 2)
          gst_amount = round(taxable_amount * configured_gst_rate / 100, 2)
          total_payable = taxable_amount + gst_amount
          deposit_applied = min(total_payable, deposit_paid)
          balance_payable = max(0.00, total_payable - deposit_applied)
        """
        unit_price = Decimal(str(winning_bid_price or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        qty_dec = Decimal(str(allocated_qty or 0))
        taxable_amount = (unit_price * qty_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        seller_state = await cls.resolve_auction_seller_state(db, auction)
        buyer_state = None
        if reg is not None:
            if auction.auction_type == AuctionType.PARTNER_TO_DEALER:
                hub = await db.get(DeliveryHub, reg.delivery_hub_id) if reg.delivery_hub_id else None
                if hub:
                    buyer_state = hub.state
                    if not buyer_state and hub.state_id:
                        buyer_state = await cls.resolve_state_name(db, hub.state_id)
            elif auction.auction_type == AuctionType.DEALER_TO_CUSTOMER:
                addr = None
                if reg.delivery_address_id:
                    from models.address import Address
                    addr = await db.get(Address, reg.delivery_address_id)
                if addr and addr.state_id:
                    buyer_state = await cls.resolve_state_name(db, addr.state_id)

        prod_obj = await db.get(Product, auction.product_id) if auction.product_id else None
        from services.tax_service import TaxService
        tax_info = await TaxService.calculate_item_tax(
            db=db,
            base_price=float(unit_price),
            qty=int(allocated_qty or 0),
            product_id=auction.product_id,
            buyer_state=buyer_state,
            seller_state=seller_state,
            is_inclusive=False,
            product=prod_obj,
            strict_state_validation=False,
        )

        is_inter_state = bool(tax_info.get("is_inter_state", False))
        cgst_rate_raw = Decimal(str(tax_info.get("cgst_rate") or 0))
        sgst_rate_raw = Decimal(str(tax_info.get("sgst_rate") or 0))
        igst_rate_raw = Decimal(str(tax_info.get("igst_rate") or 0))
        if is_inter_state:
            gst_rate = igst_rate_raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            cgst_rate = Decimal("0.00")
            sgst_rate = Decimal("0.00")
            igst_rate = gst_rate
        else:
            gst_rate = (cgst_rate_raw + sgst_rate_raw).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            cgst_rate = cgst_rate_raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            sgst_rate = sgst_rate_raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            igst_rate = Decimal("0.00")

        gst_amount = (taxable_amount * gst_rate / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if is_inter_state:
            igst_amount = gst_amount
            cgst_amount = Decimal("0.00")
            sgst_amount = Decimal("0.00")
        else:
            cgst_amount = (gst_amount / Decimal("2")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            sgst_amount = (gst_amount - cgst_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            igst_amount = Decimal("0.00")

        total_payable = (taxable_amount + gst_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        deposit_paid = (
            Decimal(str(reg.total_deposit_paid or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if reg is not None
            else Decimal("0.00")
        )
        deposit_applied = min(total_payable, deposit_paid).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        balance_payable = max(Decimal("0.00"), total_payable - deposit_applied).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        return {
            "taxable_amount": taxable_amount,
            "gst_rate": gst_rate,
            "gst_amount": gst_amount,
            "cgst_rate": cgst_rate,
            "sgst_rate": sgst_rate,
            "igst_rate": igst_rate,
            "cgst_amount": cgst_amount,
            "sgst_amount": sgst_amount,
            "igst_amount": igst_amount,
            "is_inter_state": is_inter_state,
            "buyer_state": buyer_state,
            "seller_state": seller_state,
            "total_payable": total_payable,
            "deposit_paid": deposit_paid,
            "deposit_applied": deposit_applied,
            "balance_payable": balance_payable,
        }

    @classmethod
    async def calculate_registration_deposit(
        cls,
        db: AsyncSession,
        auction: Auction,
        requested_qty: int,
        buyer_state: Optional[str] = None,
        seller_state: Optional[str] = None,
        strict_state_validation: bool = True,
    ) -> Dict[str, Any]:
        """
        Calculates deposit and dynamic GST for an auction registration.
        Uses existing TaxService dynamically according to product's TaxCategory/TaxRule
        and inter-state vs intra-state rules. Never hardcodes 18%.
        Enforces Decimal arithmetic and strict buyer/seller state validation.
        """
        deposit_per_unit = Decimal(str(auction.deposit_amount or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if not auction.deposit_enabled or deposit_per_unit <= Decimal("0"):
            return {
                "deposit_amount": 0.0,
                "gst_amount": 0.0,
                "total_deposit": 0.0,
                "cgst_amount": 0.0,
                "sgst_amount": 0.0,
                "igst_amount": 0.0,
                "is_inter_state": False,
                "amount_paise": 0,
                "deposit_amount_dec": Decimal("0.00"),
                "gst_amount_dec": Decimal("0.00"),
                "total_deposit_dec": Decimal("0.00"),
            }

        if strict_state_validation:
            if not buyer_state or not str(buyer_state).strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Buyer state is required for auction deposit tax calculation.",
                )
            if not seller_state or not str(seller_state).strip():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Seller state is required for auction deposit tax calculation.",
                )

        qty_dec = Decimal(str(requested_qty))
        base_deposit = (deposit_per_unit * qty_dec).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        from services.tax_service import TaxService
        tax_info = await TaxService.calculate_item_tax(
            db=db,
            base_price=float(deposit_per_unit),
            qty=requested_qty,
            product_id=auction.product_id,
            buyer_state=buyer_state,
            seller_state=seller_state,
            is_inclusive=False,
            strict_state_validation=strict_state_validation,
        )

        gst = Decimal(str(tax_info.get("total_tax", 0.0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total = (base_deposit + gst).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        cgst = Decimal(str(tax_info.get("cgst_amount", 0.0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        sgst = Decimal(str(tax_info.get("sgst_amount", 0.0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        igst = Decimal(str(tax_info.get("igst_amount", 0.0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        amount_paise = int((total * Decimal("100")).to_integral_value())

        return {
            "deposit_amount": float(base_deposit),
            "gst_amount": float(gst),
            "total_deposit": float(total),
            "cgst_amount": float(cgst),
            "sgst_amount": float(sgst),
            "igst_amount": float(igst),
            "is_inter_state": tax_info.get("is_inter_state", False),
            "amount_paise": amount_paise,
            "deposit_amount_dec": base_deposit,
            "gst_amount_dec": gst,
            "total_deposit_dec": total,
        }

    @classmethod
    async def get_registration_options(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
        requested_qty: Optional[int] = None,
    ) -> RegistrationOptionsResponse:
        """
        Returns eligible registration options, available hubs or addresses,
        and dynamic deposit tax previews for the current user.
        """
        res = await db.execute(
            select(Auction).options(joinedload(Auction.product)).where(Auction.id == auction_id)
        )
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # Lifecycle check
        if cls.sync_auction_lifecycle(auction):
            await db.commit()
            await db.refresh(auction)

        # Quantity check if requested_qty is provided
        if requested_qty is not None:
            if requested_qty < auction.min_bid_qty:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason=f"Requested quantity ({requested_qty}) cannot be less than minimum bid quantity ({auction.min_bid_qty}).",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )
            if requested_qty > auction.total_qty:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason=f"Requested quantity ({requested_qty}) cannot exceed total auction quantity ({auction.total_qty}).",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

        preview_qty = requested_qty if (requested_qty and requested_qty > 0) else auction.min_bid_qty
        seller_state = await cls.resolve_auction_seller_state(db, auction)

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")

        if auction.auction_type == AuctionType.PARTNER_TO_DEALER:
            if is_customer:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason="Customer users are not eligible to register for Partner-to-Dealer auctions",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            dealer = await cls.get_dealer_for_user(current_user, db)
            if not dealer or not dealer.is_active or not dealer.is_approved:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason="Only approved and active dealers are eligible to register",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            if auction.status != AuctionStatus.PUBLISHED:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason=f"Auction registrations are only accepted when PUBLISHED (current status: {auction.status.value})",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            # Check existing registration
            existing_reg_res = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.dealer_id == dealer.id,
                )
            )
            existing_reg = existing_reg_res.scalar_one_or_none()
            if existing_reg and existing_reg.registration_status == RegistrationStatus.CONFIRMED:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason="Dealer is already registered for this auction",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            # Fetch active hubs
            hubs_res = await db.execute(
                select(DeliveryHub).where(
                    DeliveryHub.dealer_id == dealer.id,
                    DeliveryHub.is_active == True,
                )
            )
            hubs = hubs_res.scalars().all()
            available_hubs = [
                RegistrationHubOption(
                    id=h.id,
                    name=h.name,
                    city=h.city,
                    state=h.state,
                    state_id=h.state_id,
                    address=h.address,
                    pincode=h.pincode,
                )
                for h in hubs
            ]

            buyer_state = hubs[0].state if (hubs and hubs[0].state) else None
            if not buyer_state and hubs and hubs[0].state_id:
                buyer_state = await cls.resolve_state_name(db, hubs[0].state_id)
            if not buyer_state:
                buyer_state = seller_state or "Karnataka"
            if not seller_state:
                seller_state = buyer_state or "Karnataka"

            preview = None
            if buyer_state and seller_state:
                calc_dict = await cls.calculate_registration_deposit(
                    db, auction, preview_qty, buyer_state=buyer_state, seller_state=seller_state, strict_state_validation=True
                )
                preview = DepositCalculationResponse(
                    deposit_amount=calc_dict["deposit_amount"],
                    gst_amount=calc_dict["gst_amount"],
                    total_deposit=calc_dict["total_deposit"],
                    cgst_amount=calc_dict.get("cgst_amount"),
                    sgst_amount=calc_dict.get("sgst_amount"),
                    igst_amount=calc_dict.get("igst_amount"),
                    is_inter_state=calc_dict.get("is_inter_state"),
                )

            return RegistrationOptionsResponse(
                eligible=True,
                auction_id=auction.id,
                auction_type=AuctionTypeEnum(auction.auction_type.value),
                status=AuctionStatusEnum(auction.status.value),
                min_bid_qty=auction.min_bid_qty,
                total_qty=auction.total_qty,
                deposit_enabled=auction.deposit_enabled,
                deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                available_hubs=available_hubs,
                deposit_preview=preview,
            )

        else:
            # DEALER_TO_CUSTOMER
            if not is_customer:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason="Only customer users are eligible to register for Dealer-to-Customer auctions",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            if auction.status != AuctionStatus.PUBLISHED:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason=f"Auction registrations are only accepted when PUBLISHED (current status: {auction.status.value})",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            # Check existing registration
            existing_reg_res = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.customer_id == current_user.id,
                )
            )
            existing_reg = existing_reg_res.scalar_one_or_none()
            if existing_reg and existing_reg.registration_status == RegistrationStatus.CONFIRMED:
                return RegistrationOptionsResponse(
                    eligible=False,
                    ineligible_reason="Customer is already registered for this auction",
                    auction_id=auction.id,
                    auction_type=AuctionTypeEnum(auction.auction_type.value),
                    status=AuctionStatusEnum(auction.status.value),
                    min_bid_qty=auction.min_bid_qty,
                    total_qty=auction.total_qty,
                    deposit_enabled=auction.deposit_enabled,
                    deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                )

            # Fetch customer saved addresses
            addrs_res = await db.execute(
                select(Address)
                .options(joinedload(Address.state_rel))
                .where(Address.customer_id == current_user.id)
            )
            addrs = addrs_res.scalars().all()
            available_addresses = [
                RegistrationAddressOption(
                    id=a.id,
                    full_name=a.full_name,
                    phone=a.phone,
                    address_line1=a.address_line1,
                    address_line2=a.address_line2,
                    city=a.city,
                    state_id=a.state_id,
                    state_name=a.state_rel.name if a.state_rel else None,
                    pincode=a.pincode,
                    address_type=a.address_type.value if hasattr(a.address_type, "value") else str(a.address_type),
                    is_default=a.is_default,
                    company_name=a.company_name,
                    gst_number=a.gst_number,
                )
                for a in addrs
            ]

            buyer_state = None
            if addrs:
                buyer_state = addrs[0].state_rel.name if addrs[0].state_rel else None

            preview = None
            if buyer_state and seller_state:
                calc_dict = await cls.calculate_registration_deposit(
                    db, auction, preview_qty, buyer_state=buyer_state, seller_state=seller_state, strict_state_validation=True
                )
                preview = DepositCalculationResponse(
                    deposit_amount=calc_dict["deposit_amount"],
                    gst_amount=calc_dict["gst_amount"],
                    total_deposit=calc_dict["total_deposit"],
                    cgst_amount=calc_dict.get("cgst_amount"),
                    sgst_amount=calc_dict.get("sgst_amount"),
                    igst_amount=calc_dict.get("igst_amount"),
                    is_inter_state=calc_dict.get("is_inter_state"),
                )

            return RegistrationOptionsResponse(
                eligible=True,
                auction_id=auction.id,
                auction_type=AuctionTypeEnum(auction.auction_type.value),
                status=AuctionStatusEnum(auction.status.value),
                min_bid_qty=auction.min_bid_qty,
                total_qty=auction.total_qty,
                deposit_enabled=auction.deposit_enabled,
                deposit_amount_per_unit=float(auction.deposit_amount or 0.0),
                is_business_profile=getattr(current_user, "is_business_profile", False),
                company_name=getattr(current_user, "company_name", None),
                gst_number=getattr(current_user, "gst_number", None),
                available_addresses=available_addresses,
                deposit_preview=preview,
            )

    @classmethod
    async def register_for_auction(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
        data: AuctionRegistrationCreate,
    ) -> Tuple[UnifiedAuctionRegistration, Optional[Payment]]:
        """
        Creates a registration for an auction with dynamic GST deposit calculation
        and payment intent generation.
        """
        res = await db.execute(
            select(Auction).options(joinedload(Auction.product)).where(Auction.id == auction_id)
        )
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # 1. Auction status precondition: MUST be PUBLISHED
        if cls.sync_auction_lifecycle(auction):
            await db.commit()
            await db.refresh(auction)

        if auction.status == AuctionStatus.SCHEDULED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Auction is not yet published. Registrations cannot be accepted in SCHEDULED status.",
            )
        if auction.status == AuctionStatus.ACTIVE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Auction is already active. Registrations are closed once bidding starts.",
            )
        if auction.status in (AuctionStatus.CLOSED, AuctionStatus.CANCELLED):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot register for an auction with status '{auction.status.value}'.",
            )
        if auction.status != AuctionStatus.PUBLISHED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Auction registrations only permitted in PUBLISHED status.",
            )

        # 2. Quantity validation
        if data.requested_qty < auction.min_bid_qty:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Requested quantity ({data.requested_qty}) cannot be less than minimum bid quantity ({auction.min_bid_qty}).",
            )
        if data.requested_qty > auction.total_qty:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Requested quantity ({data.requested_qty}) cannot exceed total auction quantity ({auction.total_qty}).",
            )

        seller_state = await cls.resolve_auction_seller_state(db, auction)
        buyer_state = None

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")

        # 3. Audience & Eligibility
        if auction.auction_type == AuctionType.PARTNER_TO_DEALER:
            if is_customer:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Customer users cannot register for Partner-to-Dealer auctions",
                )
            dealer = await cls.get_dealer_for_user(current_user, db)
            if not dealer or not dealer.is_active or not dealer.is_approved:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only approved, active dealers can register for this auction",
                )

            # Prevent creator self-registration
            if auction.creator_role == "DEALER" and auction.dealer_id == dealer.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Auction creator cannot register for their own auction",
                )
            if auction.creator_id == current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Auction creator cannot register for their own auction",
                )

            # Delivery Hub validation
            if not data.delivery_hub_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Delivery HUB must be selected for dealer auction registration",
                )
            hub_res = await db.execute(
                select(DeliveryHub).where(
                    DeliveryHub.id == data.delivery_hub_id,
                    DeliveryHub.dealer_id == dealer.id,
                    DeliveryHub.is_active == True,
                )
            )
            hub = hub_res.scalar_one_or_none()
            if not hub:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected delivery HUB is invalid, inactive, or does not belong to your dealership",
                )

            buyer_state = hub.state
            if not buyer_state and hub.state_id:
                buyer_state = await cls.resolve_state_name(db, hub.state_id)
            if not buyer_state:
                buyer_state = seller_state or "Karnataka"
            if not seller_state:
                seller_state = buyer_state or "Karnataka"

            # Duplicate check
            existing_res = await db.execute(
                select(UnifiedAuctionRegistration)
                .options(joinedload(UnifiedAuctionRegistration.payment))
                .where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.dealer_id == dealer.id,
                )
            )
            existing_reg = existing_res.scalar_one_or_none()
            if existing_reg:
                if existing_reg.registration_status == RegistrationStatus.CONFIRMED:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Dealer is already registered and confirmed for this auction",
                    )
                # If pending deposit, return existing registration and payment intent
                return existing_reg, existing_reg.payment

            bidder_type = BidderType.DEALER
            bidder_user_id = current_user.id
            dealer_id = dealer.id
            customer_id = None
            bid_for = None
            company_name = dealer.business_name
            gst_number = dealer.gst_number
            delivery_hub_id = hub.id
            delivery_address_id = None

        else:
            # DEALER_TO_CUSTOMER
            if not is_customer:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only customer users can register for Dealer-to-Customer auctions",
                )

            # Personal vs Business validation
            if not data.bid_for:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Bidding intent ('PERSONAL' or 'BUSINESS') must be specified for customer registration",
                )

            bid_for_val = data.bid_for.value if hasattr(data.bid_for, "value") else str(data.bid_for)
            if bid_for_val not in ["PERSONAL", "BUSINESS"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid bidding intent. Must be 'PERSONAL' or 'BUSINESS'.",
                )

            company_name = None
            gst_number = None

            if bid_for_val == "BUSINESS":
                has_business_profile = getattr(current_user, "is_business_profile", False) or (
                    getattr(current_user, "company_name", None) and getattr(current_user, "gst_number", None)
                )
                if not has_business_profile:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Customer does not have a verified business profile. Cannot register under BUSINESS intent.",
                    )
                company_name = getattr(current_user, "company_name", None)
                gst_number = getattr(current_user, "gst_number", None)

            # Delivery Address validation
            if not data.delivery_address_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Delivery address must be selected for customer auction registration",
                )
            addr_res = await db.execute(
                select(Address)
                .options(joinedload(Address.state_rel))
                .where(
                    Address.id == data.delivery_address_id,
                    Address.customer_id == current_user.id,
                )
            )
            addr = addr_res.scalar_one_or_none()
            if not addr:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected delivery address is invalid or does not belong to current user",
                )

            buyer_state = addr.state_rel.name if addr.state_rel else None
            if not buyer_state and addr.state_id:
                buyer_state = await cls.resolve_state_name(db, addr.state_id)

            if bid_for_val == "BUSINESS":
                if not company_name and addr.company_name:
                    company_name = addr.company_name
                if not gst_number and addr.gst_number:
                    gst_number = addr.gst_number

            # Duplicate check
            existing_res = await db.execute(
                select(UnifiedAuctionRegistration)
                .options(joinedload(UnifiedAuctionRegistration.payment))
                .where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.customer_id == current_user.id,
                )
            )
            existing_reg = existing_res.scalar_one_or_none()
            if existing_reg:
                if existing_reg.registration_status == RegistrationStatus.CONFIRMED:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Customer is already registered and confirmed for this auction",
                    )
                return existing_reg, existing_reg.payment

            bidder_type = BidderType.CUSTOMER
            bidder_user_id = None
            dealer_id = None
            customer_id = current_user.id
            bid_for = BidForType(bid_for_val)
            delivery_hub_id = None
            delivery_address_id = addr.id

        # 4. Deposit & Tax Calculation
        calc = await cls.calculate_registration_deposit(
            db, auction, data.requested_qty, buyer_state=buyer_state, seller_state=seller_state
        )

        requires_deposit = auction.deposit_enabled and calc["total_deposit"] > 0

        # 5. Create Registration record
        reg = UnifiedAuctionRegistration(
            auction_id=auction.id,
            bidder_type=bidder_type,
            bidder_user_id=bidder_user_id,
            customer_id=customer_id,
            dealer_id=dealer_id,
            requested_qty=data.requested_qty,
            bid_for=bid_for,
            company_name=company_name,
            gst_number=gst_number,
            delivery_address_id=delivery_address_id,
            delivery_hub_id=delivery_hub_id,
            deposit_amount=calc["deposit_amount"],
            gst_amount=calc["gst_amount"],
            total_deposit_paid=0.00 if requires_deposit else 0.00,
            deposit_status=DepositPaymentStatus.PENDING if requires_deposit else DepositPaymentStatus.FREE,
            registration_status=RegistrationStatus.PENDING if requires_deposit else RegistrationStatus.CONFIRMED,
        )
        try:
            db.add(reg)
            await db.flush()  # assign reg.id

            payment = None
            if requires_deposit:
                import uuid as py_uuid
                receipt_id = f"rcpt_auc_{str(reg.id)[:8]}"
                rzp_order = await RazorpayService.create_order(
                    db=db,
                    amount_inr=calc.get("total_deposit_dec", Decimal(str(calc["total_deposit"]))),
                    receipt=receipt_id,
                    notes={
                        "auction_id": str(auction.id),
                        "registration_id": str(reg.id),
                        "bidder_type": bidder_type.value,
                    },
                )
                gateway_order_id = rzp_order["id"]
                gateway_name = "MockPay" if rzp_order.get("is_mock") else "Razorpay"
                txn_id = f"AUC_DEP_{py_uuid.uuid4().hex[:12].upper()}"

                payment = Payment(
                    order_id=None,
                    payment_purpose="AUCTION_DEPOSIT",
                    auction_registration_id=reg.id,
                    amount=calc["total_deposit"],
                    payment_method=PaymentMethod.UPI,
                    status=PaymentStatus.PENDING,
                    transaction_id=txn_id,
                    gateway_order_id=gateway_order_id,
                    payment_gateway=gateway_name,
                    currency="INR",
                )
                payment._checkout_key_id = rzp_order.get("key_id")
                db.add(payment)
                await db.flush()
                reg.payment_id = payment.id

            await db.commit()
            await db.refresh(reg)
            if payment:
                await db.refresh(payment)
        except IntegrityError as ie:
            await db.rollback()
            logger.warning(f"Duplicate registration detected for auction #{auction_id}: {ie}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User or dealer has already registered for this auction.",
            )

        logger.info(
            f"Registration created for auction #{auction.id}: reg #{reg.id}, status={reg.registration_status.value}, deposit={reg.deposit_status.value}"
        )
        return reg, payment

    @classmethod
    async def verify_registration_deposit_payment(
        cls,
        db: AsyncSession,
        registration_id: UUID,
        current_user: Any,
        payment_data: AuctionRegistrationPaymentVerify,
    ) -> Tuple[UnifiedAuctionRegistration, Payment]:
        """
        Cryptographically verifies Razorpay deposit payment, updates payment and registration
        statuses idempotently under database row-level locking (SELECT ... FOR UPDATE).
        """
        res = await db.execute(
            select(UnifiedAuctionRegistration)
            .options(
                selectinload(UnifiedAuctionRegistration.auction),
            )
            .where(UnifiedAuctionRegistration.id == registration_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        reg = res.scalar_one_or_none()
        if not reg:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction registration not found")

        # Caller authorization
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        is_admin = False
        if not is_customer:
            is_admin = current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

        if not is_admin:
            if reg.bidder_type == BidderType.CUSTOMER:
                if reg.customer_id != current_user.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to pay for this registration")
            elif reg.bidder_type == BidderType.DEALER:
                dealer = await cls.get_dealer_for_user(current_user, db)
                if not dealer or reg.dealer_id != dealer.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to pay for this registration")

        # Idempotent check
        if reg.registration_status == RegistrationStatus.CONFIRMED and reg.deposit_status == DepositPaymentStatus.PAID:
            logger.info(f"Registration #{reg.id} already verified and confirmed. Returning existing record idempotently.")
            p_res = await db.execute(
                select(Payment).where(Payment.id == reg.payment_id)
            )
            return reg, p_res.scalar_one_or_none()

        # Strict payment record lookup under row-level lock
        target_payment_id = payment_data.payment_id or reg.payment_id
        if not target_payment_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No active payment associated with this registration")

        pres = await db.execute(
            select(Payment)
            .where(
                Payment.id == target_payment_id,
                Payment.auction_registration_id == reg.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        payment = pres.scalar_one_or_none()
        if not payment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Payment record for this auction registration not found or mismatched",
            )

        # Prevent old payment attempt from confirming newer attempt
        if reg.payment_id and payment.id != reg.payment_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="This payment attempt is outdated or superseded by a newer payment attempt",
            )

        if payment.status == PaymentStatus.SUCCESS:
            reg.deposit_status = DepositPaymentStatus.PAID
            reg.registration_status = RegistrationStatus.CONFIRMED
            reg.total_deposit_paid = Decimal(str(payment.amount))
            await db.commit()
            await db.refresh(reg)
            await db.refresh(payment)
            return reg, payment

        # Handle explicit client failure/cancellation
        if payment_data.simulate_success is False:
            payment.status = PaymentStatus.FAILED
            payment.failure_reason = "Payment declined or cancelled by user"
            reg.deposit_status = DepositPaymentStatus.PENDING
            reg.registration_status = RegistrationStatus.PENDING
            await db.commit()
            await db.refresh(reg)
            await db.refresh(payment)
            return reg, payment

        # Mandatory signature verification:
        rzp_order_id = payment_data.razorpay_order_id or payment.gateway_order_id
        rzp_payment_id = payment_data.razorpay_payment_id or payment_data.transaction_id
        rzp_signature = payment_data.razorpay_signature

        # Controlled development/test mock mode support
        creds = await RazorpayService.get_credentials(db)
        is_mock_sig = (not rzp_signature) or (rzp_signature in ("sig_verified_mock_token", "mock_signature", "mock_sig"))
        if creds["is_mock"] and payment_data.simulate_success is True and is_mock_sig:
            import uuid as py_uuid
            rzp_payment_id = rzp_payment_id or f"pay_mock_{py_uuid.uuid4().hex[:10]}"
            if rzp_order_id:
                rzp_signature = RazorpayService.generate_mock_signature(rzp_order_id, rzp_payment_id, creds["key_secret"])

        # Verify gateway order ID association
        if not rzp_order_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Razorpay order ID")
        if payment.gateway_order_id and rzp_order_id != payment.gateway_order_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mismatched Razorpay order ID for this registration")

        if not rzp_payment_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Razorpay payment ID")
        if not rzp_signature:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Razorpay payment signature")

        # Verify cryptographic signature using server-side secret
        is_signature_valid = await RazorpayService.verify_payment_signature(
            db=db,
            razorpay_order_id=rzp_order_id,
            razorpay_payment_id=rzp_payment_id,
            razorpay_signature=rzp_signature,
        )

        if not is_signature_valid:
            payment.status = PaymentStatus.FAILED
            payment.failure_reason = "Cryptographic signature verification failed"
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Razorpay payment signature or credentials mismatch",
            )

        # Successful verification
        payment.status = PaymentStatus.SUCCESS
        payment.transaction_id = rzp_payment_id
        payment.completed_at = datetime.now(timezone.utc)
        if payment_data.gateway:
            payment.payment_gateway = payment_data.gateway

        reg.deposit_status = DepositPaymentStatus.PAID
        reg.registration_status = RegistrationStatus.CONFIRMED
        reg.total_deposit_paid = Decimal(str(payment.amount))

        # Audit webhook event
        webhook = PaymentWebhook(
            payment_id=payment.id,
            event_type="auction.deposit.verified",
            payload={
                "registration_id": str(reg.id),
                "auction_id": str(reg.auction_id),
                "amount": payment.amount,
                "currency": payment.currency or "INR",
                "razorpay_order_id": rzp_order_id,
                "razorpay_payment_id": rzp_payment_id,
            },
            processed=True,
        )
        db.add(webhook)

        # Notification to user
        try:
            from services.notification import AppNotificationService
            from models import NotificationType
            bidder_uid = reg.bidder_user_id or (current_user.id if hasattr(current_user, "id") else None)
            if bidder_uid and not is_customer:
                await AppNotificationService.create_notification(
                    db=db,
                    user_id=bidder_uid,
                    type=NotificationType.ORDER_CONFIRMED,
                    title="Auction Registration Confirmed",
                    message=f"Your registration deposit of ₹{payment.amount} for auction '{reg.auction.title}' was successfully verified.",
                    data={"auction_id": str(reg.auction_id), "registration_id": str(reg.id)},
                )
        except Exception as e:
            logger.warning(f"Notification dispatch failed during registration confirmation: {e}")

        try:
            await db.commit()
            await db.refresh(reg)
            await db.refresh(payment)
            return reg, payment
        except IntegrityError as ie:
            await db.rollback()
            logger.info(f"Concurrent verification detected on registration #{registration_id}: {ie}. Returning committed record.")
            f_res = await db.execute(
                select(UnifiedAuctionRegistration)
                .options(selectinload(UnifiedAuctionRegistration.auction))
                .where(UnifiedAuctionRegistration.id == registration_id)
            )
            fresh_reg = f_res.scalar_one_or_none()
            fresh_pm_id = (fresh_reg.payment_id if fresh_reg and fresh_reg.payment_id else target_payment_id)
            p_res = await db.execute(
                select(Payment).where(Payment.id == fresh_pm_id)
            )
            fresh_payment = p_res.scalar_one_or_none()
            if not fresh_reg or not fresh_payment:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Concurrent payment transaction conflict")
            return fresh_reg, fresh_payment

    @classmethod
    async def retry_registration_deposit_payment(
        cls,
        db: AsyncSession,
        registration_id: UUID,
        current_user: Any,
    ) -> Tuple[UnifiedAuctionRegistration, Payment]:
        """
        Retries deposit payment for an eligible pending registration.
        Generates a new Razorpay gateway order while preserving previous attempts for audit history.
        """
        res = await db.execute(
            select(UnifiedAuctionRegistration)
            .options(
                selectinload(UnifiedAuctionRegistration.auction),
                selectinload(UnifiedAuctionRegistration.payment),
            )
            .where(UnifiedAuctionRegistration.id == registration_id)
            .with_for_update()
        )
        reg = res.scalar_one_or_none()
        if not reg:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction registration not found")

        # Caller authorization
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        is_admin = False
        if not is_customer:
            is_admin = current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

        if not is_admin:
            if reg.bidder_type == BidderType.CUSTOMER:
                if reg.customer_id != current_user.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to retry payment for this registration")
            elif reg.bidder_type == BidderType.DEALER:
                dealer = await cls.get_dealer_for_user(current_user, db)
                if not dealer or reg.dealer_id != dealer.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to retry payment for this registration")

        if reg.registration_status == RegistrationStatus.CONFIRMED and reg.deposit_status == DepositPaymentStatus.PAID:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Registration deposit is already paid and confirmed.",
            )

        if reg.registration_status == RegistrationStatus.CANCELLED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot pay deposit for cancelled registration.",
            )

        # Existing payment checks
        existing_payment = reg.payment
        if existing_payment and existing_payment.status == PaymentStatus.SUCCESS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A successful payment already exists for this registration.",
            )

        import uuid as py_uuid
        total_deposit_dec = Decimal(str(reg.deposit_amount)) + Decimal(str(reg.gst_amount))
        receipt_id = f"rcpt_auc_{str(reg.id)[:8]}_{py_uuid.uuid4().hex[:4]}"

        rzp_order = await RazorpayService.create_order(
            db=db,
            amount_inr=total_deposit_dec,
            receipt=receipt_id,
            notes={
                "auction_id": str(reg.auction_id),
                "registration_id": str(reg.id),
                "retry": "true",
            },
        )
        gateway_order_id = rzp_order["id"]
        gateway_name = "MockPay" if rzp_order.get("is_mock") else "Razorpay"
        txn_id = f"AUC_DEP_{py_uuid.uuid4().hex[:12].upper()}"

        new_payment = Payment(
            order_id=None,
            payment_purpose="AUCTION_DEPOSIT",
            auction_registration_id=reg.id,
            amount=float(total_deposit_dec),
            payment_method=PaymentMethod.UPI,
            status=PaymentStatus.PENDING,
            transaction_id=txn_id,
            gateway_order_id=gateway_order_id,
            payment_gateway=gateway_name,
            currency="INR",
        )
        new_payment._checkout_key_id = rzp_order.get("key_id")
        db.add(new_payment)
        await db.flush()

        # Update registration to point to this new active payment
        reg.payment_id = new_payment.id
        await db.commit()
        await db.refresh(reg)
        await db.refresh(new_payment)

        logger.info(
            f"Payment retry created for registration #{reg.id}: new payment #{new_payment.id}, order #{gateway_order_id}"
        )
        return reg, new_payment

    @classmethod
    async def get_my_registration(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
    ) -> Tuple[UnifiedAuctionRegistration, Optional[Payment]]:
        """
        Returns authenticated user's registration for the specified auction.
        """
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        query = select(UnifiedAuctionRegistration).options(
            joinedload(UnifiedAuctionRegistration.payment),
            joinedload(UnifiedAuctionRegistration.delivery_hub),
            joinedload(UnifiedAuctionRegistration.delivery_address),
        ).where(UnifiedAuctionRegistration.auction_id == auction_id)

        if is_customer:
            query = query.where(UnifiedAuctionRegistration.customer_id == current_user.id)
        else:
            dealer = await cls.get_dealer_for_user(current_user, db)
            if not dealer:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No registration found for current user")
            query = query.where(UnifiedAuctionRegistration.dealer_id == dealer.id)

        res = await db.execute(query)
        reg = res.scalar_one_or_none()
        if not reg:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="You are not registered for this auction")

        return reg, reg.payment

    @classmethod
    async def list_auction_registrations_for_creator(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
    ) -> List[CreatorRegistrationListItem]:
        """
        Returns list of registrations for an auction to authorized creator
        with privacy-protection and identity isolation.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        if is_customer:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Customers cannot view creator registrations")

        is_admin = current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(current_user, db)

        if not is_admin:
            if auction.creator_role == "PARTNER":
                if not current_user.partner_id or auction.partner_id != current_user.partner_id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view registrations for this auction")
            elif auction.creator_role == "DEALER":
                if not dealer or auction.dealer_id != dealer.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view registrations for this auction")
            elif auction.creator_id != current_user.id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view registrations for this auction")

        # Fetch registrations
        reg_res = await db.execute(
            select(UnifiedAuctionRegistration)
            .options(
                joinedload(UnifiedAuctionRegistration.dealer),
                joinedload(UnifiedAuctionRegistration.customer),
                joinedload(UnifiedAuctionRegistration.delivery_hub),
                joinedload(UnifiedAuctionRegistration.delivery_address).joinedload(Address.state_rel),
            )
            .where(UnifiedAuctionRegistration.auction_id == auction.id)
            .order_by(UnifiedAuctionRegistration.created_at.desc())
        )
        registrations = reg_res.scalars().all()

        items = []
        for r in registrations:
            display_name = "Unknown"
            biz_name = None
            loc_str = "N/A"

            if r.bidder_type == BidderType.DEALER and r.dealer:
                biz_name = r.dealer.business_name
                display_name = r.dealer.business_name
                if r.delivery_hub:
                    loc_str = f"Hub: {r.delivery_hub.name} ({r.delivery_hub.city or 'N/A'})"
                else:
                    loc_str = r.dealer.city or "N/A"

            elif r.bidder_type == BidderType.CUSTOMER and r.customer:
                # Mask customer last name for privacy
                fn = r.customer.full_name or "Customer"
                parts = fn.split()
                if len(parts) > 1:
                    display_name = f"{parts[0]} {parts[1][0]}***"
                else:
                    display_name = f"{fn[:2]}***" if len(fn) > 2 else fn

                if r.bid_for == BidForType.BUSINESS:
                    biz_name = r.company_name or r.customer.company_name

                if r.delivery_address:
                    st_name = r.delivery_address.state_rel.name if r.delivery_address.state_rel else ""
                    loc_str = f"{r.delivery_address.city}, {st_name}".strip(", ")
                else:
                    loc_str = "Customer Address"

            item = CreatorRegistrationListItem(
                registration_id=r.id,
                registered_at=r.created_at,
                bidder_type=BidderTypeEnum(r.bidder_type.value),
                bidder_display_name=display_name,
                business_name=biz_name,
                delivery_location=loc_str,
                bid_for=r.bid_for.value if r.bid_for else None,
                company_name=r.company_name,
                gst_number=r.gst_number,
                requested_qty=r.requested_qty,
                deposit_amount=float(r.deposit_amount or 0.0),
                gst_amount=float(r.gst_amount or 0.0),
                total_deposit_paid=float(r.total_deposit_paid or 0.0),
                deposit_status=DepositPaymentStatusEnum(r.deposit_status.value),
                registration_status=RegistrationStatusEnum(r.registration_status.value),
            )
            items.append(item)

        return items

    @classmethod
    async def place_bid(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
        bid_data: AuctionBidCreate,
    ) -> AuctionBidResponse:
        """
        Places a bid on an active auction with serialized row locking,
        strict pricing and quantity validation, single active bid policy,
        and dynamic greedy allocation recalculation.
        """
        # 1. Acquire transaction row lock on auction
        stmt = select(Auction).where(Auction.id == auction_id).with_for_update()
        auction_res = await db.execute(stmt)
        auction = auction_res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        # 2. Lifecycle sync & status checks
        lifecycle_changed = cls.sync_auction_lifecycle(auction)
        if auction.status != AuctionStatus.ACTIVE:
            if lifecycle_changed:
                await db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bidding is only permitted on active auctions (current status: {auction.status.value})",
            )

        now_utc = ensure_utc(datetime.now(timezone.utc))
        start_utc = ensure_utc(auction.scheduled_start_time)
        end_utc = ensure_utc(auction.scheduled_end_time)
        if start_utc and now_utc < start_utc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Auction has not started yet")
        if end_utc and now_utc >= end_utc:
            auction.status = AuctionStatus.CLOSED
            await db.commit()
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Auction has already closed")

        # 3. Identify bidder & resolve registration
        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")

        if auction.auction_type == AuctionType.PARTNER_TO_DEALER:
            if is_customer:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Customers cannot participate in Partner-to-Dealer auctions",
                )
            dealer = await cls.get_dealer_for_user(current_user, db)
            if not dealer or not dealer.is_active or not dealer.is_approved:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only approved, active dealers can place bids on this auction",
                )
            if (auction.creator_role == "DEALER" and auction.dealer_id == dealer.id) or (auction.creator_id == current_user.id):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Auction creator cannot bid on their own auction",
                )

            reg_res = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.dealer_id == dealer.id,
                )
            )
            reg = reg_res.scalar_one_or_none()
        elif auction.auction_type == AuctionType.DEALER_TO_CUSTOMER:
            if not is_customer:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only customers can participate in Dealer-to-Customer auctions",
                )
            if auction.creator_id == current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Auction creator cannot bid on their own auction",
                )

            reg_res = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.customer_id == current_user.id,
                )
            )
            reg = reg_res.scalar_one_or_none()
        else:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported auction type")

        if not reg:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You are not registered for this auction. Confirmed registration is required to place bids.",
            )

        if not reg.can_participate():
            if reg.registration_status != RegistrationStatus.CONFIRMED:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Registration status is {reg.registration_status.value}. Only CONFIRMED registrations can place bids.",
                )
            if reg.deposit_status not in (DepositPaymentStatus.FREE, DepositPaymentStatus.PAID):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Deposit payment is {reg.deposit_status.value}. Deposit must be paid to participate in bidding.",
                )

        # 4. Bid Quantity Validation
        chosen_qty = bid_data.bid_qty if bid_data.bid_qty is not None else reg.requested_qty
        if chosen_qty < auction.min_bid_qty:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bid quantity ({chosen_qty}) cannot be less than minimum bid quantity ({auction.min_bid_qty})",
            )
        if chosen_qty > reg.requested_qty:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bid quantity ({chosen_qty}) cannot exceed your registered quantity ({reg.requested_qty})",
            )

        # 5. Bid Amount & Increment Validation
        bid_amount_dec = Decimal(str(bid_data.bid_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        min_price_dec = Decimal(str(auction.min_bid_price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        mrp_dec = Decimal(str(auction.mrp_per_unit)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        increment_dec = Decimal(str(auction.bid_increment)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if bid_amount_dec < min_price_dec:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bid amount ({bid_amount_dec}) cannot be less than minimum bid price ({min_price_dec})",
            )
        if bid_amount_dec > mrp_dec:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bid amount ({bid_amount_dec}) cannot exceed MRP per unit ({mrp_dec}). Bids must be submitted as a per-unit price, not total order value.",
            )

        price_diff = bid_amount_dec - min_price_dec
        if increment_dec > 0:
            rem = price_diff % increment_dec
            if rem != Decimal("0"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Bid amount ({bid_amount_dec}) must be the minimum bid price ({min_price_dec}) plus an exact multiple of the bid increment ({increment_dec})",
                )

        # 6. Single Active Bid Check
        prior_bid_res = await db.execute(
            select(UnifiedAuctionBid).where(
                UnifiedAuctionBid.auction_id == auction.id,
                UnifiedAuctionBid.registration_id == reg.id,
                UnifiedAuctionBid.is_active == True,
            )
        )
        prior_active_bid = prior_bid_res.scalar_one_or_none()
        if prior_active_bid:
            prior_amount_dec = Decimal(str(prior_active_bid.bid_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if bid_amount_dec <= prior_amount_dec:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"New bid ({bid_amount_dec}) must be strictly higher than your current active bid ({prior_amount_dec})",
                )
            # Deactivate prior bid
            prior_active_bid.is_active = False
            prior_active_bid.status = BidStatus.OUTBID
            prior_active_bid.allocated_qty = 0
            prior_active_bid.is_winning = False

        # 7. Create new active bid
        new_bid = UnifiedAuctionBid(
            auction_id=auction.id,
            registration_id=reg.id,
            bidder_type=reg.bidder_type,
            customer_id=reg.customer_id,
            dealer_id=reg.dealer_id,
            bid_amount=bid_amount_dec,
            bid_qty=chosen_qty,
            allocated_qty=0,
            is_active=True,
            is_winning=False,
            status=BidStatus.ACTIVE,
        )
        db.add(new_bid)
        await db.flush()

        # 8. Recalculate dynamic allocation
        await cls.recalculate_dynamic_allocation(
            db=db,
            auction=auction,
            trigger_bid=new_bid,
            is_final=False,
        )

        await db.commit()
        await db.refresh(new_bid)

        return AuctionBidResponse(
            id=new_bid.id,
            auction_id=new_bid.auction_id,
            registration_id=new_bid.registration_id,
            bidder_type=BidderTypeEnum(new_bid.bidder_type.value),
            bid_amount=float(new_bid.bid_amount),
            bid_qty=new_bid.bid_qty,
            allocated_qty=new_bid.allocated_qty,
            is_active=new_bid.is_active,
            is_winning=new_bid.is_winning,
            status=new_bid.status.value,
            created_at=new_bid.created_at,
        )

    @classmethod
    async def recalculate_dynamic_allocation(
        cls,
        db: AsyncSession,
        auction: Auction,
        trigger_bid: Optional[UnifiedAuctionBid] = None,
        is_final: bool = False,
    ) -> AuctionAllocationSnapshot:
        """
        Deterministic greedy allocation algorithm:
        Sort active bids by:
          1. bid_amount DESC (highest price first)
          2. created_at ASC (earliest timestamp tie-breaking)
          3. id ASC (deterministic fallback)
        Allocates top-down up to auction.total_qty. Supports partial allocation for marginal bidder.
        Persists an immutable allocation snapshot.
        """
        bids_res = await db.execute(
            select(UnifiedAuctionBid)
            .where(
                UnifiedAuctionBid.auction_id == auction.id,
                UnifiedAuctionBid.is_active == True,
            )
            .order_by(
                UnifiedAuctionBid.bid_amount.desc(),
                UnifiedAuctionBid.created_at.asc(),
                UnifiedAuctionBid.id.asc(),
            )
        )
        active_bids = bids_res.scalars().all()

        total_available = auction.total_qty
        remaining_qty = total_available

        for b in active_bids:
            if remaining_qty <= 0:
                b.allocated_qty = 0
                b.is_winning = False
            elif remaining_qty >= b.bid_qty:
                b.allocated_qty = b.bid_qty
                b.is_winning = True
                remaining_qty -= b.bid_qty
            else:
                # Partial allocation for marginal bid - MUST RESPECT MOQ
                if remaining_qty >= auction.min_bid_qty:
                    b.allocated_qty = remaining_qty
                    b.is_winning = True
                    remaining_qty = 0
                else:
                    b.allocated_qty = 0
                    b.is_winning = False
                    # remaining_qty stays unallocated because it is strictly less than MOQ

        total_allocated = total_available - remaining_qty

        # Keep current_highest_bid up to date with the top active bid
        if active_bids:
            auction.current_highest_bid = Decimal(str(active_bids[0].bid_amount)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        else:
            auction.current_highest_bid = Decimal("0.00")

        snapshot_data = [
            {
                "bid_id": str(b.id),
                "registration_id": str(b.registration_id),
                "bidder_type": b.bidder_type.value,
                "bidder_id": b.customer_id if b.customer_id else (str(b.dealer_id) if b.dealer_id else None),
                "bid_amount": float(Decimal(str(b.bid_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                "bid_qty": b.bid_qty,
                "allocated_qty": b.allocated_qty,
                "is_winning": b.is_winning,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b in active_bids
        ]

        snapshot = AuctionAllocationSnapshot(
            auction_id=auction.id,
            trigger_bid_id=trigger_bid.id if trigger_bid else None,
            trigger_event="FINAL_ALLOCATION" if is_final else ("NEW_BID" if trigger_bid else "MANUAL_RECALC"),
            total_available_qty=total_available,
            total_allocated_qty=total_allocated,
            allocation_data=snapshot_data,
            is_final=is_final,
        )
        db.add(snapshot)
        await db.flush()
        return snapshot

    @classmethod
    async def get_my_bid_and_allocation(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
    ) -> MyBidAllocationResponse:
        """
        Returns authenticated bidder's current active bid, allocated quantity,
        winning status, estimated total payable, and full bidding history.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")

        if auction.auction_type == AuctionType.PARTNER_TO_DEALER:
            if is_customer:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Customers cannot participate in Partner-to-Dealer auctions")
            dealer = await cls.get_dealer_for_user(current_user, db)
            if not dealer:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Dealer profile required")
            reg_res = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.dealer_id == dealer.id,
                )
            )
            reg = reg_res.scalar_one_or_none()
        else:
            reg_res = await db.execute(
                select(UnifiedAuctionRegistration).where(
                    UnifiedAuctionRegistration.auction_id == auction.id,
                    UnifiedAuctionRegistration.customer_id == current_user.id,
                )
            )
            reg = reg_res.scalar_one_or_none()

        if not reg:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No registration found for this auction")

        # Fetch all bids for this registration
        bids_res = await db.execute(
            select(UnifiedAuctionBid)
            .where(
                UnifiedAuctionBid.auction_id == auction.id,
                UnifiedAuctionBid.registration_id == reg.id,
            )
            .order_by(UnifiedAuctionBid.created_at.desc())
        )
        all_bids = bids_res.scalars().all()

        active_bid = next((b for b in all_bids if b.is_active), None)

        allocated_qty = active_bid.allocated_qty if active_bid else 0
        is_winning = active_bid.is_winning if active_bid else False
        total_estimate = 0.0
        if active_bid and active_bid.is_winning and active_bid.allocated_qty > 0:
            est_fin = await cls.calculate_winner_financials(
                db=db,
                auction=auction,
                winning_bid_price=active_bid.bid_amount,
                allocated_qty=active_bid.allocated_qty,
                reg=reg,
            )
            total_estimate = float(est_fin["total_payable"])

        active_bid_dto = (
            AuctionBidResponse(
                id=active_bid.id,
                auction_id=active_bid.auction_id,
                registration_id=active_bid.registration_id,
                bidder_type=BidderTypeEnum(active_bid.bidder_type.value),
                bid_amount=float(active_bid.bid_amount),
                bid_qty=active_bid.bid_qty,
                allocated_qty=active_bid.allocated_qty,
                is_active=active_bid.is_active,
                is_winning=active_bid.is_winning,
                status=active_bid.status.value,
                created_at=active_bid.created_at,
            )
            if active_bid
            else None
        )

        history_dtos = [
            AuctionBidResponse(
                id=b.id,
                auction_id=b.auction_id,
                registration_id=b.registration_id,
                bidder_type=BidderTypeEnum(b.bidder_type.value),
                bid_amount=float(b.bid_amount),
                bid_qty=b.bid_qty,
                allocated_qty=b.allocated_qty,
                is_active=b.is_active,
                is_winning=b.is_winning,
                status=b.status.value,
                created_at=b.created_at,
            )
            for b in all_bids
        ]

        # Query winner outcome details if auction is CLOSED or winner record exists
        win_res = await db.execute(
            select(AuctionWinner).where(AuctionWinner.registration_id == reg.id)
        )
        winner = win_res.scalar_one_or_none()

        winner_id = None
        deadline = None
        tot_pay = None
        tax_amt_val = None
        gst_rate_val = None
        gst_amt_val = None
        cgst_rate_val = None
        sgst_rate_val = None
        igst_rate_val = None
        cgst_amt_val = None
        sgst_amt_val = None
        igst_amt_val = None
        is_inter_val = None
        bal_pay = None
        bal_paid = None
        dep_app = None
        winner_pay_status = None
        dep_refund_status = None
        ord_id = None
        ord_num = None
        inv_num = None
        forf_num = None
        forf_status = None
        win_bid_price = None
        dep_paid_val = float(reg.total_deposit_paid or 0.0)
        has_deposit_required = bool(auction.deposit_enabled)
        has_deposit_paid = has_deposit_required and dep_paid_val > 0.0
        raw_dep_status = reg.deposit_status.value if reg.deposit_status else None
        if not has_deposit_required or (dep_paid_val <= 0.0 and raw_dep_status == "FORFEITED"):
            dep_status_val = "NOT_APPLICABLE"
        else:
            dep_status_val = raw_dep_status

        if winner:
            is_winning = True
            allocated_qty = winner.allocated_qty
            winner_id = winner.id
            deadline = winner.balance_payment_deadline
            fin = await cls.calculate_winner_financials(
                db=db,
                auction=auction,
                winning_bid_price=winner.winning_bid_price,
                allocated_qty=winner.allocated_qty,
                reg=reg,
            )
            tax_amt_val = float(winner.taxable_amount) if winner.taxable_amount is not None else float(fin["taxable_amount"])
            gst_rate_val = float(winner.gst_rate) if winner.gst_rate is not None else float(fin["gst_rate"])
            gst_amt_val = float(winner.gst_amount) if winner.gst_amount is not None else float(fin["gst_amount"])
            cgst_amt_val = float(winner.cgst_amount) if winner.cgst_amount is not None else float(fin["cgst_amount"])
            sgst_amt_val = float(winner.sgst_amount) if winner.sgst_amount is not None else float(fin["sgst_amount"])
            igst_amt_val = float(winner.igst_amount) if winner.igst_amount is not None else float(fin["igst_amount"])
            is_inter_val = bool(winner.is_inter_state) if winner.is_inter_state is not None else bool(fin["is_inter_state"])
            cgst_rate_val = float(fin["cgst_rate"])
            sgst_rate_val = float(fin["sgst_rate"])
            igst_rate_val = float(fin["igst_rate"])
            tot_pay = float(winner.total_payable) if winner.taxable_amount is not None else float(fin["total_payable"])
            dep_app = float(winner.deposit_applied) if winner.taxable_amount is not None else float(fin["deposit_applied"])
            bal_pay = float(winner.balance_payable) if winner.taxable_amount is not None else float(fin["balance_payable"])
            bal_paid = float(winner.balance_paid or 0.0)
            winner_pay_status = winner.payment_status.value
            win_bid_price = float(winner.winning_bid_price)
            ord_id = winner.order_id
            if ord_id:
                o_res = await db.execute(select(Order).where(Order.id == ord_id))
                ord_obj = o_res.scalar_one_or_none()
                if ord_obj:
                    ord_num = ord_obj.order_number
                    inv_num = ord_obj.tax_invoice_no
                if not inv_num:
                    inv_res = await db.execute(
                        select(OrderInvoice.invoice_number).where(OrderInvoice.order_id == ord_id)
                    )
                    inv_num = inv_res.scalar_one_or_none()
            if winner.is_defaulted:
                if has_deposit_paid and winner.deposit_forfeited:
                    dep_refund_status = "FORFEITED"
                    forf_status = "FORFEITED"
                    fr_res = await db.execute(
                        select(AuctionForfeitureReceipt).where(AuctionForfeitureReceipt.winner_id == winner.id)
                    )
                    fr_obj = fr_res.scalar_one_or_none()
                    if fr_obj:
                        forf_num = fr_obj.receipt_number
                        forf_status = fr_obj.forfeiture_status
                else:
                    dep_refund_status = "NOT_APPLICABLE"
                    forf_status = "NOT_APPLICABLE"
            else:
                dep_refund_status = "NO_REFUND"
        elif auction.status in (AuctionStatus.CLOSED, AuctionStatus.CANCELLED):
            is_winning = False
            allocated_qty = 0
            if not has_deposit_paid:
                dep_refund_status = "NOT_APPLICABLE"
            elif reg.deposit_status == DepositPaymentStatus.REFUNDED:
                dep_refund_status = "REFUNDED"
            elif reg.deposit_status == DepositPaymentStatus.REFUND_PENDING:
                dep_refund_status = "REFUND_PENDING"
            elif reg.deposit_status == DepositPaymentStatus.REFUND_FAILED:
                dep_refund_status = "REFUND_FAILED"
            elif reg.deposit_status == DepositPaymentStatus.FORFEITED:
                dep_refund_status = "FORFEITED"
            elif reg.deposit_status == DepositPaymentStatus.PAID:
                dep_refund_status = "REFUND_PENDING"
            else:
                dep_refund_status = "NO_REFUND"

        if auction.status == AuctionStatus.CLOSED:
            if winner and winner.allocated_qty > 0:
                outcome_status = "WON"
            elif len(all_bids) > 0:
                outcome_status = "LOST"
            else:
                outcome_status = "NO_ALLOCATION"
        elif auction.status == AuctionStatus.CANCELLED:
            outcome_status = "CANCELLED"
        else:
            outcome_status = auction.status.value

        return MyBidAllocationResponse(
            auction_id=auction.id,
            registration_id=reg.id,
            requested_qty=reg.requested_qty,
            active_bid=active_bid_dto,
            allocated_qty=allocated_qty,
            is_winning=is_winning,
            total_payable_estimate=total_estimate,
            bidding_history=history_dtos,
            auction_status=auction.status.value,
            winner_id=winner_id,
            balance_payment_deadline=deadline,
            total_payable=tot_pay,
            taxable_amount=tax_amt_val,
            gst_rate=gst_rate_val,
            gst_amount=gst_amt_val,
            cgst_rate=cgst_rate_val,
            sgst_rate=sgst_rate_val,
            igst_rate=igst_rate_val,
            cgst_amount=cgst_amt_val,
            sgst_amount=sgst_amt_val,
            igst_amount=igst_amt_val,
            is_inter_state=is_inter_val,
            balance_payable=bal_pay,
            balance_paid=bal_paid,
            deposit_applied=dep_app,
            deposit_refund_status=dep_refund_status,
            winner_payment_status=winner_pay_status,
            order_id=ord_id,
            winning_bid_price=win_bid_price,
            deposit_paid=dep_paid_val,
            deposit_status=dep_status_val,
            order_number=ord_num,
            invoice_number=inv_num,
            invoice_status=("GENERATED" if inv_num else ("NOT_YET_GENERATED" if ord_id else None)),
            forfeiture_receipt_number=forf_num,
            forfeiture_status=forf_status,
            outcome_status=outcome_status,
        )

    @classmethod
    async def get_public_live_state(
        cls,
        db: AsyncSession,
        auction_id: UUID,
    ) -> PublicAuctionLiveStateResponse:
        """
        Returns real-time aggregate auction metrics for live screen display.
        Privacy-preserving: contains NO participant identities, customer IDs, or competitor bid records.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        if cls.sync_auction_lifecycle(auction):
            await db.commit()
            await db.refresh(auction)

        bids_res = await db.execute(
            select(UnifiedAuctionBid)
            .where(
                UnifiedAuctionBid.auction_id == auction.id,
                UnifiedAuctionBid.is_active == True,
            )
            .order_by(UnifiedAuctionBid.bid_amount.desc())
        )
        active_bids = bids_res.scalars().all()

        highest_bid = float(active_bids[0].bid_amount) if active_bids else None
        total_active_bids = len(active_bids)
        total_allocated = sum(b.allocated_qty for b in active_bids)
        remaining_unallocated = max(0, auction.total_qty - total_allocated)

        if highest_bid is None:
            next_min_bid = float(auction.min_bid_price)
        else:
            next_min_bid = min(float(auction.mrp_per_unit), highest_bid + float(auction.bid_increment))

        return PublicAuctionLiveStateResponse(
            auction_id=auction.id,
            status=AuctionStatusEnum(auction.status.value),
            total_qty=auction.total_qty,
            min_bid_price=float(auction.min_bid_price),
            mrp_per_unit=float(auction.mrp_per_unit),
            bid_increment=float(auction.bid_increment),
            highest_bid_price=highest_bid,
            next_min_bid_price=next_min_bid,
            total_active_bids=total_active_bids,
            total_allocated_qty=total_allocated,
            remaining_unallocated_qty=remaining_unallocated,
        )

    @classmethod
    async def list_creator_bids(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
    ) -> List[CreatorBidListItem]:
        """
        Creator-only endpoint: returns all bids (active & historical) with bidder display names.
        Enforces tenant isolation and access control.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        if is_customer:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Customers cannot view creator bids")

        is_admin = current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(current_user, db)

        if not is_admin:
            if auction.creator_role == "PARTNER":
                if not current_user.partner_id or auction.partner_id != current_user.partner_id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view bids for this auction")
            elif auction.creator_role == "DEALER":
                if not dealer or auction.dealer_id != dealer.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view bids for this auction")
            elif auction.creator_id != current_user.id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view bids for this auction")

        bids_res = await db.execute(
            select(UnifiedAuctionBid)
            .options(
                joinedload(UnifiedAuctionBid.registration),
                joinedload(UnifiedAuctionBid.customer),
                joinedload(UnifiedAuctionBid.dealer),
            )
            .where(UnifiedAuctionBid.auction_id == auction.id)
            .order_by(UnifiedAuctionBid.created_at.desc())
        )
        bids = bids_res.scalars().all()

        items = []
        for b in bids:
            display_name = "Unknown"
            comp_name = None
            if b.bidder_type == BidderType.DEALER and b.dealer:
                display_name = b.dealer.business_name
                comp_name = b.dealer.business_name
            elif b.bidder_type == BidderType.CUSTOMER and b.customer:
                fn = b.customer.full_name or "Customer"
                parts = fn.split()
                if len(parts) > 1:
                    display_name = f"{parts[0]} {parts[1][0]}***"
                else:
                    display_name = f"{fn[:2]}***" if len(fn) > 2 else fn
                if b.registration and b.registration.company_name:
                    comp_name = b.registration.company_name

            items.append(
                CreatorBidListItem(
                    bid_id=b.id,
                    registration_id=b.registration_id,
                    bidder_type=BidderTypeEnum(b.bidder_type.value),
                    bidder_display_name=display_name,
                    company_name=comp_name,
                    bid_amount=float(b.bid_amount),
                    bid_qty=b.bid_qty,
                    allocated_qty=b.allocated_qty,
                    is_winning=b.is_winning,
                    is_active=b.is_active,
                    created_at=b.created_at,
                )
            )

        return items

    @classmethod
    async def list_creator_allocation_snapshots(
        cls,
        db: AsyncSession,
        auction_id: UUID,
        current_user: Any,
    ) -> List[CreatorAllocationSnapshotResponse]:
        """
        Creator-only endpoint: returns all allocation snapshots for audit and history tracking.
        """
        res = await db.execute(select(Auction).where(Auction.id == auction_id))
        auction = res.scalar_one_or_none()
        if not auction:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auction not found")

        is_customer = getattr(current_user, "is_customer", False) or not hasattr(current_user, "role")
        if is_customer:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Customers cannot view allocation snapshots")

        is_admin = current_user.role in [UserRole.SUPER_ADMIN, UserRole.ADMIN]
        dealer = await cls.get_dealer_for_user(current_user, db)

        if not is_admin:
            if auction.creator_role == "PARTNER":
                if not current_user.partner_id or auction.partner_id != current_user.partner_id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view snapshots for this auction")
            elif auction.creator_role == "DEALER":
                if not dealer or auction.dealer_id != dealer.id:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view snapshots for this auction")
            elif auction.creator_id != current_user.id:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized to view snapshots for this auction")

        snaps_res = await db.execute(
            select(AuctionAllocationSnapshot)
            .where(AuctionAllocationSnapshot.auction_id == auction.id)
            .order_by(AuctionAllocationSnapshot.created_at.desc())
        )
        snapshots = snaps_res.scalars().all()

        return [
            CreatorAllocationSnapshotResponse(
                snapshot_id=s.id,
                trigger_event=s.trigger_event,
                trigger_bid_id=s.trigger_bid_id,
                total_available_qty=s.total_available_qty,
                total_allocated_qty=s.total_allocated_qty,
                allocation_data=s.allocation_data,
                is_final=s.is_final,
                created_at=s.created_at,
            )
            for s in snapshots
        ]




