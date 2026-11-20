from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
from datetime import datetime
import re

class PartnerWarehouseBase(BaseModel):
    name: str = Field(..., min_length=2, max_length=255, description="Warehouse facility name")
    address: str = Field(..., min_length=3, description="Street address")
    city: str = Field(..., min_length=2, max_length=100, description="City")
    state: Optional[str] = Field(None, max_length=100, description="State / Province")
    state_id: Optional[int] = None
    country_id: Optional[int] = None
    pincode: str = Field(..., description="Six-digit postal code")
    lat_long: Optional[str] = Field(None, description="Optional GPS coordinates (latitude,longitude)")
    contact_person: Optional[str] = Field(None, max_length=100)
    phone: Optional[str] = Field(None, max_length=50)
    emergency_phone: Optional[str] = Field(None, max_length=50)
    operating_hours: Optional[str] = Field(None, max_length=100, description="e.g. 09:00 - 18:00 Mon-Sat")
    capacity: Optional[str] = Field(None, max_length=100, description="Facility square footage or pallet capacity")
    notes: Optional[str] = None

    @field_validator("name", "address", "city")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Field cannot be empty or only whitespace")
        return v.strip()

    @field_validator("pincode")
    @classmethod
    def validate_pincode(cls, v: str) -> str:
        cleaned = v.strip() if v else ""
        if not re.match(r"^\d{6}$", cleaned):
            raise ValueError("Pincode must be a valid 6-digit numeric postal code")
        return cleaned

    @field_validator("lat_long")
    @classmethod
    def validate_lat_long(cls, v: Optional[str]) -> Optional[str]:
        if not v or not v.strip():
            return None
        cleaned = v.strip()
        parts = cleaned.split(",")
        if len(parts) == 2:
            try:
                lat = float(parts[0].strip())
                lon = float(parts[1].strip())
                if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                    raise ValueError("Coordinates out of range (-90..90, -180..180)")
            except ValueError as ex:
                raise ValueError(f"Invalid coordinate format: {ex}")
        return cleaned

class PartnerWarehouseCreate(PartnerWarehouseBase):
    pass

class PartnerWarehouseUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=255)
    address: Optional[str] = Field(None, min_length=3)
    city: Optional[str] = Field(None, min_length=2, max_length=100)
    state: Optional[str] = None
    state_id: Optional[int] = None
    country_id: Optional[int] = None
    pincode: Optional[str] = None
    lat_long: Optional[str] = None
    contact_person: Optional[str] = None
    phone: Optional[str] = None
    emergency_phone: Optional[str] = None
    operating_hours: Optional[str] = None
    capacity: Optional[str] = None
    notes: Optional[str] = None

    @field_validator("pincode")
    @classmethod
    def validate_optional_pincode(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not re.match(r"^\d{6}$", cleaned):
            raise ValueError("Pincode must be a valid 6-digit numeric postal code")
        return cleaned

    @field_validator("lat_long")
    @classmethod
    def validate_optional_lat_long(cls, v: Optional[str]) -> Optional[str]:
        if not v or not v.strip():
            return None
        cleaned = v.strip()
        parts = cleaned.split(",")
        if len(parts) == 2:
            try:
                lat = float(parts[0].strip())
                lon = float(parts[1].strip())
                if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                    raise ValueError("Coordinates out of range (-90..90, -180..180)")
            except ValueError as ex:
                raise ValueError(f"Invalid coordinate format: {ex}")
        return cleaned

class PartnerWarehouseResponse(PartnerWarehouseBase):
    id: int
    partner_id: Optional[int] = None
    is_active: bool
    is_primary: bool
    is_showroom: bool
    hub_type: Optional[str] = "Warehouse"
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    stored_skus_count: Optional[int] = 0
    total_physical_stock: Optional[int] = 0

    class Config:
        from_attributes = True

class PartnerWarehouseDetailResponse(PartnerWarehouseResponse):
    pass
