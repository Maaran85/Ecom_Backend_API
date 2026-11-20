from uuid import UUID
from pydantic import BaseModel, Field
from typing import Optional, List
from datetime import datetime
from models.inventory import MovementType

# Stock Movement
class StockMovementResponse(BaseModel):
    id: int
    product_id: UUID
    movement_type: MovementType
    quantity: int
    stock_before: int
    stock_after: int
    reference_id: Optional[int] = None
    reference_type: Optional[str] = None
    user_id: Optional[int] = None
    notes: Optional[str] = None
    created_at: datetime
    
    class Config:
        from_attributes = True

# Stock Alert
class StockAlertCreate(BaseModel):
    product_id: UUID
    threshold: int = Field(default=10, ge=0)
    notify_admin: bool = True
    notify_dealer: bool = True

class StockAlertUpdate(BaseModel):
    threshold: Optional[int] = Field(None, ge=0)
    is_active: Optional[bool] = None
    notify_admin: Optional[bool] = None
    notify_dealer: Optional[bool] = None

class StockAlert(BaseModel):
    id: int
    product_id: UUID
    threshold: int
    is_active: bool
    last_alerted_at: Optional[datetime] = None
    notify_admin: bool
    notify_dealer: bool
    created_at: datetime
    
    class Config:
        from_attributes = True

# Bulk Stock Update
class BulkStockUpdateItem(BaseModel):
    product_id: UUID
    quantity: int = Field(..., description="New stock quantity")
    notes: Optional[str] = None

class BulkStockUpdateRequest(BaseModel):
    updates: List[BulkStockUpdateItem]

class BulkStockUpdateResponse(BaseModel):
    success_count: int
    failed_count: int
    results: List[dict]

class HubStockAdd(BaseModel):
    product_id: UUID
    quantity: int = Field(..., description="Quantity of stock to add")


# ==================== PARTNER INVENTORY SCHEMAS ====================

class PartnerStockInRequest(BaseModel):
    product_id: UUID
    hub_id: int
    quantity: int = Field(..., gt=0, description="Quantity of stock to add; must be strictly greater than 0")
    reference_type: Optional[str] = Field("purchase_order", description="Reference type (e.g. purchase_order, consignment, inbound)")
    reference_id: Optional[str] = None
    notes: Optional[str] = None
    partner_id: Optional[int] = Field(None, description="Explicit Partner ID when admin performs stock-in on behalf of partner")


class PartnerStockInResponse(BaseModel):
    success: bool = True
    message: str
    product_id: UUID
    product_name: str
    hub_id: int
    hub_name: str
    quantity_added: int
    stock_before: int
    stock_after: int
    movement_id: int
    created_at: datetime


class PartnerProductStockResponse(BaseModel):
    product_id: UUID
    product_name: str
    hub_id: Optional[int] = None
    hub_name: Optional[str] = None
    physical_stock: int
    committed_stock: int
    available_stock: int
    hub_breakdown: Optional[List[dict]] = None


class PartnerMovementItem(BaseModel):
    id: int
    product_id: UUID
    product_name: Optional[str] = None
    hub_id: Optional[int] = None
    hub_name: Optional[str] = None
    movement_type: str
    quantity: int
    stock_before: int
    stock_after: int
    reference_type: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class PartnerAuthorizedHubOption(BaseModel):
    id: int
    name: str
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    address: str
    is_active: bool
    partner_id: Optional[int] = None
    dealer_id: Optional[UUID] = None
    is_direct_partner_hub: bool = False
    is_primary: bool = False
    facility_code: Optional[str] = None

