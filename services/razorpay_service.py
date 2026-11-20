"""
Unified Razorpay Payment Gateway Service
Provides order creation, cryptographic signature verification, and webhook validation.
Reuses PlatformPaymentSettings and core settings.
"""
import hmac
import hashlib
import logging
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Dict, Any, Tuple
import razorpay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from models.payment_settings import PlatformPaymentSettings

logger = logging.getLogger(__name__)


class RazorpayService:
    @classmethod
    async def get_credentials(cls, db: AsyncSession) -> Dict[str, Any]:
        """
        Retrieves active Razorpay credentials from PlatformPaymentSettings.
        Falls back to core config settings.
        Controls mock mode strictly via environment and configuration.
        """
        # 1. Check PlatformPaymentSettings
        res = await db.execute(
            select(PlatformPaymentSettings).where(
                PlatformPaymentSettings.provider_type.ilike("%razorpay%"),
                PlatformPaymentSettings.is_active.is_(True),
            )
        )
        db_setting = res.scalar_one_or_none()

        if db_setting and db_setting.api_key and db_setting.api_secret:
            return {
                "key_id": db_setting.api_key,
                "key_secret": db_setting.api_secret,
                "webhook_secret": db_setting.webhook_secret or settings.RAZORPAY_WEBHOOK_SECRET,
                "is_live": db_setting.is_live,
                "is_mock": False,
            }

        # 2. Check environment / settings fallback
        if settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET:
            return {
                "key_id": settings.RAZORPAY_KEY_ID,
                "key_secret": settings.RAZORPAY_KEY_SECRET,
                "webhook_secret": settings.RAZORPAY_WEBHOOK_SECRET,
                "is_live": settings.ENVIRONMENT.lower() == "production",
                "is_mock": False,
            }

        # 3. Fallback check for Mock mode
        is_production = settings.ENVIRONMENT.lower() == "production"
        if is_production:
            logger.error("Razorpay credentials are not configured in production environment!")
            raise RuntimeError("Razorpay payment gateway is not configured for production.")

        # In non-production environments (development / testing):
        return {
            "key_id": "rzp_test_mockkey12345",
            "key_secret": "mock_secret_key_67890",
            "webhook_secret": settings.RAZORPAY_WEBHOOK_SECRET or "mock_webhook_secret_key",
            "is_live": False,
            "is_mock": True,
        }

    @classmethod
    async def get_client(cls, db: AsyncSession) -> Tuple[razorpay.Client, Dict[str, Any]]:
        """Instantiates and returns the official Razorpay Client along with credentials metadata."""
        creds = await cls.get_credentials(db)
        client = razorpay.Client(auth=(creds["key_id"], creds["key_secret"]))
        return client, creds

    @classmethod
    async def create_order(
        cls,
        db: AsyncSession,
        amount_inr: Decimal,
        receipt: str,
        currency: str = "INR",
        notes: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Creates a Razorpay order.
        Amount is converted to paise using Decimal arithmetic to prevent binary float inaccuracies.
        """
        if currency != "INR":
            raise ValueError(f"Unsupported currency: {currency}. Only INR is supported.")

        amount_dec = Decimal(str(amount_inr)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if amount_dec <= Decimal("0"):
            raise ValueError("Order amount must be greater than zero.")

        amount_paise = int((amount_dec * Decimal("100")).to_integral_value())

        client, creds = await cls.get_client(db)

        if creds["is_mock"]:
            mock_order_id = f"order_mock_{uuid.uuid4().hex[:14]}"
            logger.info(f"Created MOCK Razorpay order {mock_order_id} for amount ₹{amount_dec} ({amount_paise} paise)")
            return {
                "id": mock_order_id,
                "entity": "order",
                "amount": amount_paise,
                "amount_paid": 0,
                "amount_due": amount_paise,
                "currency": "INR",
                "receipt": receipt,
                "status": "created",
                "notes": notes or {},
                "key_id": creds["key_id"],
                "is_mock": True,
            }

        data = {
            "amount": amount_paise,
            "currency": currency,
            "receipt": receipt,
            "notes": notes or {},
        }
        order = client.order.create(data=data)
        order["key_id"] = creds["key_id"]
        order["is_mock"] = False
        return order

    @classmethod
    async def verify_payment_signature(
        cls,
        db: AsyncSession,
        razorpay_order_id: str,
        razorpay_payment_id: str,
        razorpay_signature: str,
    ) -> bool:
        """
        Cryptographically verifies the Razorpay payment signature using HMAC-SHA256.
        Works identically in mock and production modes using server-side secret.
        """
        if not razorpay_order_id or not razorpay_payment_id or not razorpay_signature:
            logger.warning("Payment signature verification failed: Missing required fields.")
            return False

        client, creds = await cls.get_client(db)
        key_secret = creds["key_secret"]

        # 1. Cryptographic HMAC-SHA256 calculation
        payload = f"{razorpay_order_id}|{razorpay_payment_id}".encode("utf-8")
        generated_signature = hmac.new(
            key_secret.encode("utf-8"), payload, hashlib.sha256
        ).hexdigest()

        is_valid = hmac.compare_digest(generated_signature, razorpay_signature)
        if not is_valid:
            logger.warning(
                f"Signature verification mismatch for order {razorpay_order_id}, payment {razorpay_payment_id}"
            )
            return False

        # 2. In live/non-mock mode, verify payment with Razorpay API
        if not creds["is_mock"]:
            try:
                payment_entity = client.payment.fetch(razorpay_payment_id)
                if payment_entity.get("order_id") != razorpay_order_id:
                    logger.warning(
                        f"Gateway payment {razorpay_payment_id} belongs to order {payment_entity.get('order_id')}, expected {razorpay_order_id}"
                    )
                    return False
                if payment_entity.get("status") not in ["authorized", "captured"]:
                    logger.warning(
                        f"Gateway payment {razorpay_payment_id} status is {payment_entity.get('status')}, expected authorized/captured"
                    )
                    return False
            except Exception as e:
                logger.error(f"Error fetching gateway payment {razorpay_payment_id} from Razorpay: {e}")
                return False

        return True

    @classmethod
    async def verify_webhook_signature(
        cls,
        db: AsyncSession,
        raw_body: bytes,
        signature: str,
    ) -> bool:
        """
        Cryptographically verifies the Razorpay webhook signature using HMAC-SHA256.
        """
        if not signature or not raw_body:
            return False

        creds = await cls.get_credentials(db)
        webhook_secret = creds.get("webhook_secret")
        if not webhook_secret:
            logger.error("Cannot verify webhook: Razorpay webhook secret is not configured.")
            return False

        expected_signature = hmac.new(
            webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()

        return hmac.compare_digest(expected_signature, signature)

    @classmethod
    def generate_mock_signature(cls, order_id: str, payment_id: str, secret: str = "mock_secret_key_67890") -> str:
        """Helper to generate a valid HMAC-SHA256 signature for mock/test assertions."""
        payload = f"{order_id}|{payment_id}".encode("utf-8")
        return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
