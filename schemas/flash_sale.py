from uuid import UUID
from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
from datetime import datetime, timezone


def compute_campaign_status(campaign, now: Optional[datetime] = None) -> str:
    """Derive authoritative campaign lifecycle status using UTC time."""
    raw_status = (getattr(campaign, "status", None) or "").upper()
    if raw_status == "CANCELLED" or not getattr(campaign, "is_active", True):
        return "CANCELLED"
    if raw_status == "DRAFT":
        return "DRAFT"

    if now is None:
        now = datetime.now(timezone.utc)
    start = getattr(campaign, "start_time", None)
    end = getattr(campaign, "end_time", None)
    if start is not None and start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)

    if start is not None and now < start:
        return "SCHEDULED"
    if end is not None and now > end:
        return "EXPIRED"
    return "ACTIVE"


# ─── Partner Admin Campaign Schemas ───────────────────────────────────────────

class FlashSaleBase(BaseModel):
    name: str
    description: Optional[str] = None
    discount_percentage: Optional[float] = Field(None, gt=0, le=100)
    start_time: datetime
    end_time: datetime
    product_ids: Optional[List[UUID]] = None
    category_ids: Optional[List[int]] = None
    dealer_id: Optional[UUID] = None

    @field_validator("name")
    @classmethod
    def validate_name_non_empty(cls, v: str) -> str:
        cleaned = (v or "").strip()
        if not cleaned:
            raise ValueError("Campaign name cannot be empty")
        return cleaned


class FlashSaleCreate(FlashSaleBase):
    is_draft: bool = False
    is_active: bool = True


class FlashSaleUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    is_draft: Optional[bool] = None
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def validate_name_if_present(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            cleaned = v.strip()
            if not cleaned:
                raise ValueError("Campaign name cannot be empty")
            return cleaned
        return v


class CampaignParticipantSummary(BaseModel):
    id: int
    campaign_id: int
    dealer_id: UUID
    dealer_name: Optional[str] = None
    discount_percentage: float
    product_ids: List[UUID] = []
    products_count: int = 0
    status: str
    joined_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class FlashSale(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    discount_percentage: Optional[float] = None
    start_time: datetime
    end_time: datetime
    status: str = "SCHEDULED"
    is_active: bool
    partner_id: Optional[int] = None
    created_by_user_id: Optional[int] = None
    participants_count: int = 0
    product_ids: Optional[List[UUID]] = None
    category_ids: Optional[List[int]] = None
    dealer_id: Optional[UUID] = None
    created_at: datetime
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class FlashSaleDetail(FlashSale):
    participants: List[CampaignParticipantSummary] = []


class FlashSaleWithProducts(FlashSale):
    """Flash sale with product details"""
    products: Optional[List[dict]] = None


# ─── Dealer Campaign Participation Schemas ────────────────────────────────────

class DealerParticipationJoin(BaseModel):
    discount_percentage: float = Field(..., gt=0, le=100)
    product_ids: List[UUID] = Field(default_factory=list)


class DealerParticipationUpdate(BaseModel):
    discount_percentage: Optional[float] = Field(None, gt=0, le=100)
    product_ids: Optional[List[UUID]] = None


class DealerCampaignResponse(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    start_time: datetime
    end_time: datetime
    status: str
    is_active: bool
    is_participating: bool = False
    participation_id: Optional[int] = None
    participation_status: Optional[str] = None
    discount_percentage: Optional[float] = None
    product_ids: List[UUID] = []
    products_count: int = 0
    joined_at: Optional[datetime] = None
    created_at: datetime

    class Config:
        from_attributes = True
