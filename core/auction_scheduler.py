import asyncio
import logging
from core.database import SessionLocal
from services.auction_service import AuctionService

logger = logging.getLogger(__name__)


async def sync_auction_lifecycle_job():
    """Checks and transitions PUBLISHED and ACTIVE auctions based on timestamps."""
    try:
        async with SessionLocal() as db:
            await AuctionService.sync_all_active_auctions(db)
    except Exception as e:
        logger.error(f"Error in sync_auction_lifecycle_job: {e}")


async def start_auction_lifecycle_scheduler(interval_seconds: int = 30):
    """
    Runs continuously in the background to automatically transition auctions:
    - PUBLISHED -> ACTIVE when scheduled_start_time arrives.
    - ACTIVE -> CLOSED when scheduled_end_time arrives.
    """
    logger.info("Starting auction lifecycle background scheduler...")
    while True:
        await sync_auction_lifecycle_job()
        await asyncio.sleep(interval_seconds)
