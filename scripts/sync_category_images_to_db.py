"""
Populate `categories.image_url` in PostgreSQL from the local `uploads/categories`
and `uploads/subcategories` assets using the canonical name mapping.

Usage:
    python scripts/sync_category_images_to_db.py
"""
import asyncio
import sys
from pathlib import Path
from sqlalchemy import select

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.database import SessionLocal
from models.product import Category

CATEGORY_IMAGE_MAP = {
    "men's fashion": "categories/cat-fashion.jpg",
    "fashion": "categories/cat-fashion.jpg",
    "electronics": "categories/cat-electronics.jpg",
    "home & furniture": "categories/cat-furniture.jpg",
    "furniture": "categories/cat-furniture.jpg",
    "appliances": "categories/cat-appliances.jpg",
    "decor": "categories/cat-decor.jpg",
    # Subcategories
    "laptops": "subcategories/sub-laptops.jpg",
    "smart wearables": "subcategories/sub-smartwearables.jpg",
    "smart watches": "subcategories/sub-smartwearables.jpg",
    "fitness bands": "subcategories/sub-smartwearables.jpg",
    "audio": "subcategories/sub-audio.jpg",
    "headphones": "subcategories/sub-audio.jpg",
    "earbuds": "subcategories/sub-audio.jpg",
    "bluetooth speakers": "subcategories/sub-audio.jpg",
    "projectors": "subcategories/sub-projectors.jpg",
    "lightings": "subcategories/sub-lightings.jpg",
    "lighting": "subcategories/sub-lightingdecor.jpg",
    "lighting decor": "subcategories/sub-lightingdecor.jpg",
    "cameras & accessories": "subcategories/sub-cameras.jpg",
    "cameras": "subcategories/sub-cameras.jpg",
    "dslr": "subcategories/sub-cameras.jpg",
    "mirrorless": "subcategories/sub-cameras.jpg",
    "accessories": "subcategories/sub-smartwearables.jpg",
    "wall decor": "subcategories/sub-walldecor.jpg",
    "fountain": "subcategories/sub-fountain.jpg",
    "garden decor": "subcategories/sub-gardendecor.jpg",
    "table decor": "subcategories/sub-tabledecor.jpg",
    "festive decor": "subcategories/sub-festivedecor.jpg",
    "office deor": "subcategories/sub-officedecor.jpg",
    "office decor": "subcategories/sub-officedecor.jpg",
    "top wear": "subcategories/sub-topwear.jpg",
    "bottom wear": "subcategories/sub-topwear.jpg",
    "footwear": "subcategories/sub-topwear.jpg",
    "washing machine": "subcategories/sub-washingmachine.jpg",
    "air conditioner": "subcategories/sub-ac.jpg",
    "refrigerator": "subcategories/sub-refrigerator.jpg",
    "kitchen & dining": "subcategories/sub-kitchen.jpg",
    "cookware": "subcategories/sub-kitchen.jpg",
    "kitchen appliances": "subcategories/sub-kitchen.jpg",
    "tableware": "subcategories/sub-kitchen.jpg",
    "home decor": "subcategories/sub-tabledecor.jpg",
    "wall art": "subcategories/sub-walldecor.jpg",
    "clocks": "subcategories/sub-tabledecor.jpg",
    "showpieces": "subcategories/sub-tabledecor.jpg",
    "beds": "subcategories/sub-furniture.jpg",
    "sofas": "subcategories/sub-furniture.jpg",
    "dining tables": "subcategories/sub-furniture.jpg",
    "office chairs": "subcategories/sub-furniture.jpg",
    "bathroom": "subcategories/sub-tabledecor.jpg",
    "travel kits": "subcategories/sub-topwear.jpg",
}


def resolve_image_path(name: str) -> str | None:
    key = (name or "").strip().lower()
    if key in CATEGORY_IMAGE_MAP:
        return CATEGORY_IMAGE_MAP[key]
    for k, path in CATEGORY_IMAGE_MAP.items():
        if k in key or key in k:
            return path
    return None


async def sync():
    async with SessionLocal() as db:
        res = await db.execute(select(Category).where(Category.is_deleted == False).order_by(Category.id))
        cats = res.scalars().all()
        updated = 0
        unmatched = []
        for cat in cats:
            mapped = resolve_image_path(cat.name)
            if mapped:
                # Update if empty or currently pointing to external unsplash URL
                if not cat.image_url or cat.image_url.startswith("http"):
                    cat.image_url = mapped
                    updated += 1
            else:
                if not cat.image_url:
                    unmatched.append((cat.id, cat.name, cat.parent_id))

        await db.commit()
        print(f"Total active categories: {len(cats)}")
        print(f"Updated image_url in DB: {updated}")
        print(f"Unmatched (still NULL): {len(unmatched)}")
        for row in unmatched:
            print("  UNMATCHED:", row)


if __name__ == "__main__":
    asyncio.run(sync())
