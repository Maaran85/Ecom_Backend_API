import uuid
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy import Column, Integer, String, Float, Boolean, DateTime, JSON, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from core.database import Base


class FlashSale(Base):
    __tablename__ = "flash_sales"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)  # "Weekend Sale", "Diwali Mega Sale"
    description = Column(String, nullable=True)

    # Legacy optional discount (no longer required for Partner Admin campaigns;
    # individual dealer discounts live on CampaignParticipation).
    discount_percentage = Column(Float, nullable=True)

    # Time period
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=False)

    # Legacy applicability fields (kept nullable for backward compatibility)
    product_ids = Column(JSON, nullable=True)
    category_ids = Column(JSON, nullable=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id", ondelete="CASCADE"), nullable=True)

    # Lifecycle & Ownership
    status = Column(String(20), default="SCHEDULED", nullable=False, server_default="SCHEDULED")
    is_active = Column(Boolean, default=True, nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    partner_id = Column(Integer, ForeignKey("partners.id", ondelete="SET NULL"), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    participations = relationship(
        "CampaignParticipation",
        back_populates="campaign",
        cascade="all, delete-orphan",
    )


class CampaignParticipation(Base):
    __tablename__ = "campaign_participations"
    __table_args__ = (
        UniqueConstraint("campaign_id", "dealer_id", name="uq_campaign_dealer_participation"),
    )

    id = Column(Integer, primary_key=True, index=True)
    campaign_id = Column(Integer, ForeignKey("flash_sales.id", ondelete="CASCADE"), nullable=False, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id", ondelete="CASCADE"), nullable=False, index=True)

    discount_percentage = Column(Float, nullable=False)
    product_ids = Column(JSON, nullable=True, default=list)

    # ACTIVE | WITHDRAWN
    status = Column(String(20), default="ACTIVE", nullable=False, server_default="ACTIVE")

    joined_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    campaign = relationship("FlashSale", back_populates="participations")
    dealer = relationship("Dealer")
