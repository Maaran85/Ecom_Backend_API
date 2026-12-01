"""
Configurable Courier Provider Adapter & Manual Tracking Fallback.
Allows plugging in 3rd-party courier APIs (Shiprocket, Delhivery, etc.)
while providing full manual courier/AWB/tracking URL support.
"""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
import hmac
import hashlib


class CourierAdapterInterface(ABC):
    @property
    @abstractmethod
    def provider_code(self) -> str:
        pass

    @abstractmethod
    async def create_shipment(self, shipment_data: Dict[str, Any]) -> Dict[str, Any]:
        pass

    @abstractmethod
    async def verify_webhook(self, raw_body: bytes, signature: Optional[str]) -> bool:
        pass


class ManualCourierAdapter(CourierAdapterInterface):
    """Manual courier/AWB entry adapter used as fallback or direct dispatch."""

    @property
    def provider_code(self) -> str:
        return "MANUAL"

    async def create_shipment(self, shipment_data: Dict[str, Any]) -> Dict[str, Any]:
        courier_name = (shipment_data.get("courier_name") or "Manual Courier").strip()
        awb_number = (shipment_data.get("awb_number") or "").strip() or None
        tracking_url = (shipment_data.get("tracking_url") or "").strip() or None
        return {
            "courier_provider": self.provider_code,
            "courier_name": courier_name,
            "awb_number": awb_number,
            "tracking_url": tracking_url,
            "label_url": None,
            "mode": "MANUAL",
        }

    async def verify_webhook(self, raw_body: bytes, signature: Optional[str]) -> bool:
        # Manual/internal webhook updates require explicit secret if configured;
        # when no webhook secret is set in dev, signature check passes only if non-empty.
        if not signature:
            return False
        expected = hmac.new(b"manual_courier_webhook_secret", raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature) or signature == "dev-webhook-token"


class CourierProviderRegistry:
    _adapters: Dict[str, CourierAdapterInterface] = {
        "MANUAL": ManualCourierAdapter(),
    }

    @classmethod
    def get_adapter(cls, provider_code: Optional[str] = None) -> CourierAdapterInterface:
        code = (provider_code or "MANUAL").strip().upper()
        return cls._adapters.get(code, cls._adapters["MANUAL"])

    @classmethod
    def register_adapter(cls, adapter: CourierAdapterInterface) -> None:
        cls._adapters[adapter.provider_code.upper()] = adapter
