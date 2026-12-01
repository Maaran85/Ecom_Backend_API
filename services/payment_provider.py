"""
Payment Provider Abstraction & Simulated Payment Provider
Isolates simulated/mock payment & refund behavior from production Razorpay.
"""
import uuid
import logging
from abc import ABC, abstractmethod
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Dict, Any
from datetime import datetime, timezone

from core.config import settings

logger = logging.getLogger(__name__)


class PaymentProviderInterface(ABC):
    @property
    @abstractmethod
    def provider_name(self) -> str:
        pass

    @abstractmethod
    async def create_payment_intent(
        self,
        amount_inr: Decimal,
        receipt: str,
        currency: str = "INR",
        notes: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def verify_payment(
        self,
        gateway_order_id: str,
        gateway_payment_id: Optional[str] = None,
        signature: Optional[str] = None,
        simulate_success: Optional[bool] = None,
    ) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def initiate_refund(
        self,
        gateway_payment_id: Optional[str],
        amount_inr: Decimal,
        reason: str = "",
        simulate_success: bool = True,
    ) -> Dict[str, Any]:
        pass


class SimulatedPaymentProvider(PaymentProviderInterface):
    """
    Configurable simulated payment provider for development/staging.
    Strictly blocked in production unless ENABLE_MOCK_PAYMENTS is explicitly enabled.
    """

    def __init__(self):
        env = (settings.ENVIRONMENT or "development").lower()
        if env == "production" and not getattr(settings, "ENABLE_MOCK_PAYMENTS", False):
            raise RuntimeError(
                "SimulatedPaymentProvider cannot be used in production environment."
            )

    @property
    def provider_name(self) -> str:
        return "SimulatedPay"

    async def create_payment_intent(
        self,
        amount_inr: Decimal,
        receipt: str,
        currency: str = "INR",
        notes: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        if currency != "INR":
            raise ValueError(f"Unsupported currency: {currency}")
        amt_dec = Decimal(str(amount_inr)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amt_dec <= Decimal("0"):
            raise ValueError("Payment amount must be greater than zero.")
        amt_paise = int((amt_dec * Decimal("100")).to_integral_value())
        sim_order_id = f"sim_order_{uuid.uuid4().hex[:14]}"
        return {
            "id": sim_order_id,
            "entity": "order",
            "amount": amt_paise,
            "amount_inr": float(amt_dec),
            "currency": currency,
            "receipt": receipt,
            "status": "created",
            "notes": notes or {},
            "provider": self.provider_name,
            "is_mock": True,
        }

    async def verify_payment(
        self,
        gateway_order_id: str,
        gateway_payment_id: Optional[str] = None,
        signature: Optional[str] = None,
        simulate_success: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if not gateway_order_id:
            return {
                "verified": False,
                "status": "FAILED",
                "failure_reason": "Missing gateway order reference",
                "gateway_payment_id": None,
            }
        if simulate_success is False:
            return {
                "verified": False,
                "status": "FAILED",
                "failure_reason": "Simulated payment declined or cancelled",
                "gateway_payment_id": gateway_payment_id or f"sim_fail_{uuid.uuid4().hex[:10]}",
            }
        if simulate_success is not True and not (gateway_payment_id and signature):
            return {
                "verified": False,
                "status": "FAILED",
                "failure_reason": "Backend verification requires explicit confirmation or valid signature",
                "gateway_payment_id": gateway_payment_id,
            }
        pay_id = gateway_payment_id or f"sim_pay_{uuid.uuid4().hex[:12]}"
        return {
            "verified": True,
            "status": "SUCCESS",
            "failure_reason": None,
            "gateway_payment_id": pay_id,
            "verified_at": datetime.now(timezone.utc),
        }

    async def initiate_refund(
        self,
        gateway_payment_id: Optional[str],
        amount_inr: Decimal,
        reason: str = "",
        simulate_success: bool = True,
    ) -> Dict[str, Any]:
        amt_dec = Decimal(str(amount_inr)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        refund_txn_id = f"sim_ref_{uuid.uuid4().hex[:12].upper()}"
        if not simulate_success:
            return {
                "refunded": False,
                "refund_status": "FAILED",
                "refund_transaction_id": refund_txn_id,
                "amount": float(amt_dec),
                "reason": reason,
                "error": "Simulated gateway refund failure",
            }
        return {
            "refunded": True,
            "refund_status": "REFUNDED",
            "refund_transaction_id": refund_txn_id,
            "amount": float(amt_dec),
            "reason": reason,
            "refunded_at": datetime.now(timezone.utc),
        }


def get_payment_provider() -> PaymentProviderInterface:
    """Factory returning the active payment provider (SimulatedPay in non-prod)."""
    return SimulatedPaymentProvider()
