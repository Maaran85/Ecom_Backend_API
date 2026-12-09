from sqlalchemy import Column, Integer, String, Float, ForeignKey, Boolean, DateTime, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from sqlalchemy.dialects.postgresql import UUID
from core.database import Base
import uuid

class OrderInvoice(Base):
    __tablename__ = "order_invoices"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    dealer_id = Column(UUID(as_uuid=True), ForeignKey("dealers.id"), nullable=True, index=True)
    partner_id = Column(Integer, ForeignKey("partners.id"), nullable=True, index=True)
    
    invoice_number = Column(String, unique=True, index=True, nullable=False)
    invoice_date = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    
    # Financial totals for this specific seller's portion
    taxable_amount = Column(Float, nullable=False, default=0.0)
    cgst_amount = Column(Float, nullable=False, default=0.0)
    sgst_amount = Column(Float, nullable=False, default=0.0)
    igst_amount = Column(Float, nullable=False, default=0.0)
    total_tax = Column(Float, nullable=False, default=0.0)
    total_amount = Column(Float, nullable=False, default=0.0)
    tax_amount = Column(Float, nullable=False, default=0.0)
    pdf_url = Column(String, nullable=True)
    
    is_reverse_charge = Column(Boolean, default=False, nullable=False)
    line_items_snapshot = Column(JSON, nullable=True)
    
    # Relationships
    order = relationship("Order", backref="invoices")
    dealer = relationship("Dealer")
    partner = relationship("Partner")
