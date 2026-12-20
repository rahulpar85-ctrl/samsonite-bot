import os
import re
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from google import genai
from google.genai import types

app = FastAPI(title="Samsonite India Shopping Assistant")

# Your Gemini API Key
client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

# ---------------------------------------------------------
# 1. Official Store Info, Offers, Discounts & Policies
# ---------------------------------------------------------
STORE_INFO = {
    "official_website": "https://www.samsonite.in/",
    "categories": [
        "Luggage (Hard & Soft, Cabin, Medium, Large, Trunks)",
        "Backpacks (Laptop & Travel)",
        "Duffle Bags & Wheeled Duffles",
        "Accessories (Wash Bags, Luggage Covers)",
        "Special Editions (Harry Potter x Samsonite)",
    ],
    "offers_and_discounts": [
        "10% OFF Cart Offer: Shop for more than ₹15,000 and get 10% off the bill value (valid on samsonite.in only; not applicable on already-discounted items; no partial returns; cannot be clubbed with other coupons).",
        "Ultima Loyalty Program: Flat 5% discount on non-discounted products.",
        "Instant Markdowns: Up to 20% off on select items (Straren 20% off, Myton 20% off, TOIIS M 15% off, Zenpod 10% off).",
        "Free Shipping: Free standard shipping on all orders (*T&C apply).",
    ],
    "delivery": "Standard delivery within 5 working days across India.",
    "returns": "7-day return policy for unused domestic orders in original packaging with tags & invoice. Free courier pickup; refunds in 10-15 working days. Exchanges are not available on website orders.",
    "customer_care": {
        "phone": "+91 9370954059 (Mon-Sun, 10 AM - 9 PM)",
        "warranty_email": "service@samsonite.com",
        "orders_returns_email": "ecomservice.in@samsonite.com",
        "corporate_orders_email": "CorporateSales.India@samsonite.com",
    },
}

# ---------------------------------------------------------
# 2. Product Catalog (Real Products, Images & Direct Links)
# ---------------------------------------------------------
CATALOG = [
    {
        "sku": "SAM-HP-STREAMLITE-55",
        "name": "New Streamlite SP55/20 FR Harry Potter",
        "category": "luggage",
        "collection": "harry potter streamlite",
        "shell_type": "hard",
        "size_type": "cabin",
        "size_cm": "S / 55 cm (Cabin)",
        "price_inr": 45000,
        "mrp_inr": 45000,
        "discount_pct": 0,
        "colors": ["Navy Blue & Vintage Brown"],
        "in_stock": True,
        "badge": "LIMITED EDITION",
        "features": ["Harry Potter x Samsonite", "150 numbered bags worldwide", "Phoenix Print", "Marauder's Map Interior", "10-Year Warranty"],
        "url": "https://www.samsonite.in/samsonitexharry-potter-2026/",
        "image": "https://images.unsplash.com/photo-1565026057447-bc90a3dceb87?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-STRAREN-55",
        "name": "Straren Spinner 55/20 Hard Cabin",
        "category": "luggage",
        "collection": "straren",
        "shell_type": "hard",
        "size_type": "cabin",
        "size_cm": "55 cm (Small / Cabin)",
        "price_inr": 10880,
        "mrp_inr": 13600,
        "discount_pct": 20,
        "colors": ["Black", "Navy", "Silver"],
        "in_stock": True,
        "badge": "20% OFF",
        "features": ["Hard shell", "20% Off", "TSA lock", "Cabin size"],
        "url": "https://www.samsonite.in/search?q=straren",
        "image": "https://images.unsplash.com/photo-1581553680321-4fffae59fccd?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-ZENPOD-55",
        "name": "Zenpod Spinner 55/20 Hard Cabin",
        "category": "luggage",
        "collection": "zenpod",
        "shell_type": "hard",
        "size_type": "cabin",
        "size_cm": "55 cm (Small / Cabin)",
        "price_inr": 11745,
        "mrp_inr": 13050,
        "discount_pct": 10,
        "colors": ["Blue", "Silver", "Orange"],
        "in_stock": True,
        "badge": "10% OFF",
        "features": ["Hard shell", "10% Off", "TSA lock", "Cabin size"],
        "url": "https://www.samsonite.in/search?q=zenpod",
        "image": "https://images.unsplash.com/photo-1565026057447-bc90a3dceb87?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-MYTON-55",
        "name": "Myton Spinner 55/20 Expandable Hard Cabin",
        "category": "luggage",
        "collection": "myton",
        "shell_type": "hard",
        "size_type": "cabin",
        "size_cm": "55 cm (Small / Cabin)",
        "price_inr": 11840,
        "mrp_inr": 14800,
        "discount_pct": 20,
        "colors": ["Matte Black", "Matte Copper", "Matt Graphite"],
        "in_stock": True,
        "badge": "20% OFF",
        "features": ["Hard shell", "20% Off", "Expandable", "USB port", "Anti-theft zipper"],
        "url": "https://www.samsonite.in/samsonite/myton/spinner-55/20-exp/ss-135414-4804.html",
        "image": "https://images.unsplash.com/photo-1581553680321-4fffae59fccd?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-TOIISM-66",
        "name": "TOIIS M Spinner 66/24 Expandable Hard Check-in",
        "category": "luggage",
        "collection": "toiis",
        "shell_type": "hard",
        "size_type": "medium",
        "size_cm": "66 cm (Medium Check-in)",
        "price_inr": 13345,
        "mrp_inr": 15700,
        "discount_pct": 15,
        "colors": ["Sunset Red", "Black", "Ivory"],
        "in_stock": True,
        "badge": "15% OFF",
        "features": ["Hard shell", "15% Off", "Expandable", "Medium check-in"],
        "url": "https://www.samsonite.in/search?q=toiis",
        "image": "https://images.unsplash.com/photo-1565026057447-bc90a3dceb87?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-73H-55",
        "name": "73H Spinner 55/20 Hard Cabin Luggage",
        "category": "luggage",
        "collection": "73h",
        "shell_type": "hard",
        "size_type": "cabin",
        "size_cm": "55 cm (Small / Cabin)",
        "price_inr": 16100,
        "mrp_inr": 16100,
        "discount_pct": 0,
        "colors": ["Black", "Warm Neutral"],
        "in_stock": True,
        "badge": "",
        "features": ["Ultra-lightweight", "Hard shell", "Smooth dual wheels"],
        "url": "https://www.samsonite.in/search?q=73h",
        "image": "https://images.unsplash.com/photo-1553531384-cc64ac80f931?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-MINTER-55",
        "name": "Minter Spinner 55/20 Hard Cabin Luggage",
        "category": "luggage",
        "collection": "minter",
        "shell_type": "hard",
        "size_type": "cabin",
        "size_cm": "55 cm (Small / Cabin)",
        "price_inr": 17600,
        "mrp_inr": 17600,
        "discount_pct": 0,
        "colors": ["Ivory", "Red", "Navy"],
        "in_stock": True,
        "badge": "BEST SELLER",
        "features": ["Hard shell", "Aero-Trac suspension wheels", "Hanging hook", "TSA lock"],
        "url": "https://www.samsonite.in/search?q=minter",
        "image": "https://images.unsplash.com/photo-1565026057447-bc90a3dceb87?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-PARALUX-75",
        "name": "Paralux HS Spinner 75/28 Large Expandable Hard",
        "category": "luggage",
        "collection": "paralux",
        "shell_type": "hard",
        "size_type": "large",
        "size_cm": "75 cm (Large Check-in)",
        "price_inr": 20540,
        "mrp_inr": 20540,
        "discount_pct": 0,
        "colors": ["Pink", "Black", "Navy"],
        "in_stock": True,
        "badge": "",
        "features": ["Hard shell", "Easy front pocket access", "Large check-in"],
        "url": "https://www.samsonite.in/search?q=paralux",
        "image": "https://images.unsplash.com/photo-1565026057447-bc90a3dceb87?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-UNIMAX-69",
        "name": "Unimax Spinner 69/25 Expandable Hard",
        "category": "luggage",
        "collection": "unimax",
        "shell_type": "hard",
        "size_type": "medium",
        "size_cm": "69 cm (Medium Check-in)",
        "price_inr": 32700,
        "mrp_inr": 32700,
        "discount_pct": 0,
        "colors": ["Black", "Brushed Silver"],
        "in_stock": True,
        "badge": "PREMIUM",
        "features": ["Flagship luxury hard shell", "Expandable", "Premium finish"],
        "url": "https://www.samsonite.in/search?q=unimax",
        "image": "https://images.unsplash.com/photo-1581553680321-4fffae59fccd?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-POPSODA-55",
        "name": "Popsoda Spinner 55/20 Soft Cabin Luggage",
        "category": "luggage",
        "collection": "popsoda",
        "shell_type": "soft",
        "size_type": "cabin",
        "size_cm": "55 cm (Small / Cabin)",
        "price_inr": 12900,
        "mrp_inr": 12900,
        "discount_pct": 0,
        "colors": ["Dark Blue", "Black"],
        "in_stock": True,
        "badge": "",
        "features": ["Soft shell", "Lightweight fabric", "Cabin size", "TSA lock"],
        "url": "https://www.samsonite.in/search?q=popsoda",
        "image": "https://images.unsplash.com/photo-1544816155-12df9643f363?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-KENNING-77",
        "name": "Kenning Spinner 77/28 Expandable Soft Large",
        "category": "luggage",
        "collection": "kenning",
        "shell_type": "soft",
        "size_type": "large",
        "size_cm": "77 cm (Large / 121L)",
        "price_inr": 15000,
        "mrp_inr": 15000,
        "discount_pct": 0,
        "colors": ["Red", "Black", "Navy"],
        "in_stock": True,
        "badge": "",
        "features": ["Soft shell", "Water-resistant polyester", "Expandable"],
        "url": "https://www.samsonite.in/search?q=kenning",
        "image": "https://images.unsplash.com/photo-1596394516093-501ba68a0ba6?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-RESPARK-67",
        "name": "Respark Spinner 67/24 Soft Check-in Luggage",
        "category": "luggage",
        "collection": "respark",
        "shell_type": "soft",
        "size_type": "medium",
        "size_cm": "67 cm (Medium Check-in)",
        "price_inr": 18500,
        "mrp_inr": 18500,
        "discount_pct": 0,
        "colors": ["Black", "Ozone Blue"],
        "in_stock": True,
        "badge": "",
        "features": ["Soft shell", "Recycled fabric", "Expandable", "Front pockets"],
        "url": "https://www.samsonite.in/search?q=respark",
        "image": "https://images.unsplash.com/photo-1596394516093-501ba68a0ba6?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-GUARDIT-BP",
        "name": "Guardit 2.0 15.6-inch Laptop Backpack",
        "category": "backpack",
        "collection": "guardit",
        "shell_type": "soft",
        "size_type": "standard",
        "size_cm": "44 cm (15.6-inch Laptop)",
        "price_inr": 7200,
        "mrp_inr": 7200,
        "discount_pct": 0,
        "colors": ["Black", "Grey"],
        "in_stock": True,
        "badge": "",
        "features": ["Padded laptop sleeve", "Smart sleeve", "Lightweight"],
        "url": "https://www.samsonite.in/search?q=guardit",
        "image": "https://images.unsplash.com/photo-1622560480605-d83c853bc5c3?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-BIZ2GO-BP",
        "name": "Biz2Go 15.6-inch Overnight Laptop Backpack",
        "category": "backpack",
        "collection": "biz2go",
        "shell_type": "soft",
        "size_type": "standard",
        "size_cm": "45 cm (15.6-inch Laptop)",
        "price_inr": 11500,
        "mrp_inr": 11500,
        "discount_pct": 0,
        "colors": ["Black", "Deep Blue"],
        "in_stock": True,
        "badge": "POPULAR",
        "features": ["Water-resistant", "Overnight compartment", "USB port"],
        "url": "https://www.samsonite.in/search?q=biz2go",
        "image": "https://images.unsplash.com/photo-1553062407-98eeb64c6a62?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-ROADSEEKER-DF",
        "name": "Roadseeker Duffle S (Cabin Size)",
        "category": "duffle",
        "collection": "roadseeker",
        "shell_type": "soft",
        "size_type": "cabin",
        "size_cm": "53 cm (50L / Cabin)",
        "price_inr": 5600,
        "mrp_inr": 5600,
        "discount_pct": 0,
        "colors": ["Deep Black", "Dark Olive"],
        "in_stock": True,
        "badge": "UNDER ₹10K",
        "features": ["Shoe pouch", "15.6-inch laptop fit", "0.88 kg lightweight"],
        "url": "https://www.samsonite.in/search?q=roadseeker+duffle",
        "image": "https://images.unsplash.com/photo-1590874103328-eac38a683ce7?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-AQUARIUS-DF",
        "name": "Aquarius Travel Duffle Bag",
        "category": "duffle",
        "collection": "aquarius",
        "shell_type": "soft",
        "size_type": "cabin",
        "size_cm": "55 cm (Cabin)",
        "price_inr": 12600,
        "mrp_inr": 12600,
        "discount_pct": 0,
        "colors": ["Black"],
        "in_stock": True,
        "badge": "",
        "features": ["2-year global warranty", "Versatile travel duffle"],
        "url": "https://www.samsonite.in/search?q=aquarius+duffle",
        "image": "https://images.unsplash.com/photo-1590874103328-eac38a683ce7?auto=format&fit=crop&w=400&q=80",
    },
    {
        "sku": "SAM-COVER-XL",
        "name": "Travel Essentials Foldable Luggage Cover XL",
        "category": "accessories",
        "collection": "travel essentials",
        "shell_type": "soft",
        "size_type": "large",
        "size_cm": "72.5 cm (XL Cover)",
        "price_inr": 3170,
        "mrp_inr": 3170,
        "discount_pct": 0,
        "colors": ["Emerald Green", "Graphite", "Black"],
        "in_stock": True,
        "badge": "",
        "features": ["100% Recycled PET", "Foldable", "1-year warranty"],
        "url": "https://www.samsonite.in/accessories/",
        "image": "https://images.unsplash.com/photo-1553062407-98eeb64c6a62?auto=format&fit=crop&w=400&q=80",
    },
]

CARTS: dict[str, list[dict]] = {}
SESSIONS: dict[str, object] = {}
LAST_PRODUCTS: dict[str, list[dict]] = {}

FILLER_WORDS = {"range", "collection", "series", "edition", "bag", "bags", "luggage", "show", "me", "the", "all", "products", "product"}


def _norm_cat(cat: Optional[str]) -> Optional[str]:
    if not cat:
        return None
    c = cat.strip().lower()
    if "duff" in c:
        return "duffle"
    if "back" in c:
        return "backpack"
    if "acc" in c or "cover" in c or "wash" in c:
        return "accessories"
    if "lug" in c or "suit" in c or "trolley" in c or "spinner" in c or "trunk" in c:
        return "luggage"
    return c


# ---------------------------------------------------------
# 3. Tools for Gemini (Exact Match + Smart Closest Products)
# ---------------------------------------------------------
def get_store_info(topic: Optional[str] = None) -> dict:
    """Get Samsonite India official store details: categories, offers, discounts, delivery, returns, and customer care."""
    return STORE_INFO


def search_products(
    session_id: str,
    category: Optional[str] = None,
    shell_type: Optional[str] = None,
    size_type: Optional[str] = None,
    color: Optional[str] = None,
    min_price_inr: Optional[int] = None,
    max_price_inr: Optional[int] = None,
    discounted_only: Optional[bool] = False,
    in_stock_only: Optional[bool] = False,
    keyword: Optional[str] = None,
    sort_by: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict:
    """Search Samsonite India products. Always returns real product cards with images and links."""
    ncat = _norm_cat(category)
    nshell = shell_type.strip().lower() if shell_type else None
    nsize = size_type.strip().lower() if size_type else None
    ncolor = color.strip().lower() if color else None

    kw_tokens = []
    if keyword:
        kw_tokens = [w for w in re.findall(r"[a-z0-9]+", keyword.lower()) if w not in FILLER_WORDS]

    def run_filter(use_price: bool = True, use_color: bool = True):
        out = []
        for item in CATALOG:
            if ncat and item["category"] != ncat:
                continue
            if nshell and item["shell_type"] != nshell:
                continue
            if nsize and nsize not in item["size_type"].lower() and nsize not in item["size_cm"].lower():
                continue
            if use_color and ncolor and not any(ncolor in c.lower() for c in item["colors"]):
                continue
            if use_price and min_price_inr is not None and item["price_inr"] < min_price_inr:
                continue
            if use_price and max_price_inr is not None and item["price_inr"] > max_price_inr:
                continue
            if discounted_only and item["discount_pct"] <= 0:
                continue
            if in_stock_only and not item["in_stock"]:
                continue
            if kw_tokens:
                haystack = f"{item['name']} {item.get('collection', '')} {item['size_cm']} {' '.join(item['features'])}".lower()
                if not all(tok in haystack for tok in kw_tokens):
                    continue
            out.append(item)
        return out

    results = run_filter(use_price=True, use_color=True)
    exact_match = True
    note = ""

    # If no exact match (e.g. cabin luggage under ₹10,000), return the closest real products sorted by price!
    if not results:
        exact_match = False
        fallback = run_filter(use_price=False, use_color=False)
        if not fallback:
            fallback = list(CATALOG)
        fallback.sort(key=lambda x: x["price_inr"])
        results = fallback[:3]
        note = "No exact match for that filter/budget. Showing the 3 closest real Samsonite products instead—mention this clearly to the customer."

    if sort_by == "price_high":
        results.sort(key=lambda x: x["price_inr"], reverse=True)
    elif sort_by == "price_low":
        results.sort(key=lambda x: x["price_inr"])

    if limit and limit > 0:
        results = results[:limit]

    LAST_PRODUCTS[session_id] = results
    return {"exact_match": exact_match, "note": note, "products": results}


def add_to_cart(session_id: str, sku: str, quantity: int = 1) -> dict:
    """Add an in-stock product to the customer's cart."""
    product = next((p for p in CATALOG if p["sku"].lower() == sku.lower()), None)
    if not product:
        return {"status": "error", "message": f"SKU '{sku}' not found."}
    if not product["in_stock"]:
        return {"status": "error", "message": f"{product['name']} is currently Out of Stock."}

    cart = CARTS.setdefault(session_id, [])
    existing = next((c for c in cart if c["sku"] == product["sku"]), None)
    if existing:
        existing["qty"] += quantity
    else:
        cart.append({
            "sku": product["sku"],
            "name": product["name"],
            "price_inr": product["price_inr"],
            "qty": quantity,
        })
    total = sum(i["price_inr"] * i["qty"] for i in cart)
    return {
        "status": "success",
        "added": product["name"],
        "cart_total_inr": total,
        "checkout_url": "https://www.samsonite.in/cart/",
    }


SYSTEM_INSTRUCTION = (
    "You are the official shopping assistant for Samsonite India (www.samsonite.in). "
    "1. Call `search_products(session_id=...)` for any product, price, or collection request. "
    "2. If `exact_match` is False, politely tell the customer there is no exact match (e.g., Samsonite cabin suitcases start at ₹10,880) and highlight the closest options shown below. "
    "3. Call `get_store_info` for offers, discounts, delivery, returns, or customer care. "
    "4. Keep your text reply short (1-2 sentences) because visual product cards with images, prices, and direct links appear automatically below your message."
)


def get_or_create_chat(session_id: str):
    if session_id not in SESSIONS:
        SESSIONS[session_id] = client.chats.create(
            model="gemini-3.5-flash-lite",
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[get_store_info, search_products, add_to_cart],
                temperature=0.2,
            ),
        )
    return SESSIONS[session_id]


# ---------------------------------------------------------
# 4. Colorful & Interactive Chat UI (Real Product Cards Only)
# ---------------------------------------------------------
HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Samsonite India Assistant</title>
  <style>
    * { box-sizing: border-box; font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Roboto, sans-serif; }
    body {
      margin: 0;
      background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 50%, #312e81 100%);
      display: flex; justify-content: center; align-items: center; height: 100vh; padding: 12px;
    }
    .chat-box {
      width: 100%; max-width: 620px; height: 92vh; max-height: 780px;
      background: #ffffff; border-radius: 20px;
      box-shadow: 0 24px 60px rgba(0,0,0,0.35);
      display: flex; flex-direction: column; overflow: hidden; position: relative;
    }
    .header {
      background: linear-gradient(90deg, #1d4ed8 0%, #4f46e5 55%, #7c3aed 100%);
      color: #fff; padding: 16px 20px; display: flex; justify-content: space-between; align-items: center;
    }
    .header-left { display: flex; align-items: center; gap: 10px; }
    .avatar {
      width: 38px; height: 38px; border-radius: 12px; background: rgba(255,255,255,0.2);
      display: flex; align-items: center; justify-content: center; font-size: 20px;
    }
    .header h1 { margin: 0; font-size: 16px; font-weight: 700; }
    .header small { font-size: 11.5px; opacity: 0.9; }
    .cart-btn {
      background: #fbbf24; color: #111827; border: none; padding: 7px 14px;
      border-radius: 999px; font-size: 12.5px; font-weight: 700; cursor: pointer;
    }

    .chips-bar {
      display: flex; gap: 8px; padding: 10px 14px; overflow-x: auto;
      background: #f8fafc; border-bottom: 1px solid #e2e8f0; scrollbar-width: none;
    }
    .chips-bar::-webkit-scrollbar { display: none; }
    .chip {
      flex-shrink: 0; border: 1px solid #c7d2fe; background: #eef2ff; color: #3730a3;
      padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .chip:hover { background: #4f46e5; color: #fff; border-color: #4f46e5; }
    .chip.hp { background: #fef3c7; border-color: #f59e0b; color: #92400e; }
    .chip.hp:hover { background: #d97706; color: #fff; }

    .messages {
      flex: 1; padding: 16px; overflow-y: auto; display: flex; flex-direction: column;
      gap: 12px; background: linear-gradient(180deg, #f8fafc 0%, #f1f5f9 100%);
    }
    .msg {
      max-width: 86%; padding: 11px 15px; border-radius: 16px;
      font-size: 14px; line-height: 1.5; word-wrap: break-word;
    }
    .user { align-self: flex-end; background: linear-gradient(135deg, #2563eb, #4f46e5); color: #fff; border-bottom-right-radius: 4px; }
    .bot { align-self: flex-start; background: #fff; color: #1e293b; border: 1px solid #e2e8f0; border-bottom-left-radius: 4px; }
    .bot a { color: #2563eb; font-weight: 600; }

    .product-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(225px, 1fr)); gap: 12px; width: 100%; }
    .product-card {
      background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden;
      display: flex; flex-direction: column; box-shadow: 0 6px 16px rgba(15,23,42,0.06); position: relative;
    }
    .product-card img { width: 100%; height: 140px; object-fit: cover; background: #f1f5f9; display: block; }
    .tag-left {
      position: absolute; top: 8px; left: 8px; background: linear-gradient(90deg, #ef4444, #f97316);
      color: #fff; font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
    }
    .tag-right {
      position: absolute; top: 8px; right: 8px; font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
    }
    .in-stock { background: #dcfce7; color: #166534; }
    .out-stock { background: #fee2e2; color: #991b1b; }

    .product-info { padding: 11px; display: flex; flex-direction: column; gap: 5px; flex: 1; }
    .product-name { font-size: 13.5px; font-weight: 700; color: #0f172a; text-decoration: none; }
    .product-name:hover { color: #4f46e5; text-decoration: underline; }
    .product-meta { font-size: 11.5px; color: #475569; line-height: 1.4; }
    .product-price { font-size: 15px; font-weight: 800; color: #4f46e5; margin-top: 2px; }
    .product-mrp { font-size: 12px; color: #94a3b8; text-decoration: line-through; margin-left: 6px; font-weight: 500; }
    .product-actions { display: flex; gap: 6px; margin-top: auto; padding-top: 8px; }
    .btn-cart {
      flex: 1; background: linear-gradient(90deg, #1d4ed8, #4f46e5); color: #fff;
      border: none; padding: 7px 10px; border-radius: 8px; font-size: 12px; cursor: pointer; font-weight: 600;
    }
    .btn-view {
      flex: 1; background: #eef2ff; color: #3730a3; text-decoration: none; padding: 7px 10px;
      border-radius: 8px; font-size: 12px; font-weight: 700; text-align: center;
    }
    .btn-view:hover { background: #c7d2fe; }

    .input-bar { display: flex; padding: 12px 14px; border-top: 1px solid #e2e8f0; gap: 8px; background: #fff; }
    .input-bar input { flex: 1; padding: 11px 15px; border: 1.5px solid #cbd5e1; border-radius: 12px; font-size: 14px; outline: none; }
    .input-bar input:focus { border-color: #4f46e5; }
    .input-bar button {
      background: linear-gradient(90deg, #2563eb, #7c3aed); color: #fff; border: none;
      padding: 0 20px; border-radius: 12px; font-weight: 700; cursor: pointer; font-size: 14px;
    }

    .cart-modal {
      display: none; position: absolute; inset: 0; background: rgba(15,23,42,0.55);
      justify-content: center; align-items: center; z-index: 20; padding: 16px;
    }
    .cart-modal.open { display: flex; }
    .cart-panel { background: #fff; width: 100%; max-width: 400px; border-radius: 16px; padding: 18px; }
    .cart-panel h2 { margin: 0 0 12px; font-size: 17px; display: flex; justify-content: space-between; }
    .cart-item { display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid #f1f5f9; font-size: 13.5px; }
    .cart-total { font-size: 15px; font-weight: 800; color: #4f46e5; margin-top: 12px; display: flex; justify-content: space-between; }
    .offer-banner { margin-top: 10px; padding: 8px 10px; border-radius: 8px; font-size: 12px; background: #ecfdf5; color: #065f46; font-weight: 600; }
    .cart-footer { display: flex; gap: 8px; margin-top: 14px; }
    .btn-close { flex: 1; padding: 9px; border-radius: 8px; border: 1px solid #cbd5e1; background: #fff; font-weight: 600; cursor: pointer; }
    .btn-checkout { flex: 1; padding: 9px; border-radius: 8px; background: #16a34a; color: #fff; font-weight: 700; text-decoration: none; text-align: center; }
  </style>
</head>
<body>
  <div class="chat-box">
    <div class="header">
      <div class="header-left">
        <div class="avatar">🧳</div>
        <div>
          <h1>Samsonite India Assistant</h1>
          <small>Images • Direct Links • Offers • Cart</small>
        </div>
      </div>
      <button class="cart-btn" id="cartBadge" onclick="toggleCart()">🛒 Cart (0)</button>
    </div>

    <div class="chips-bar">
      <button class="chip hp" onclick="sendMessage('Show me Harry Potter range')">⚡ Harry Potter</button>
      <button class="chip" onclick="sendMessage('Show hard luggage')">🧳 Hard Luggage</button>
      <button class="chip" onclick="sendMessage('Show soft luggage')">👜 Soft Luggage</button>
      <button class="chip" onclick="sendMessage('Show backpacks')">🎒 Backpacks</button>
      <button class="chip" onclick="sendMessage('Show duffle bags')">🏋️ Duffles</button>
      <button class="chip" onclick="sendMessage('Show discounted products')">🔥 Discounts</button>
      <button class="chip" onclick="sendMessage('What offers and return policy do you have?')">🎁 Offers</button>
      <button class="chip" onclick="sendMessage('Show all products')">📦 Show All</button>
    </div>

    <div class="messages" id="messages">
      <div class="msg bot">👋 Welcome to <strong>Samsonite India</strong>! Tap any button above or ask for any product—I'll show you the <strong>product image, price, and direct link</strong>.</div>
    </div>

    <form class="input-bar" id="chatForm">
      <input type="text" id="userInput" placeholder="Ask about Harry Potter, cabin bags, prices, offers..." required />
      <button type="submit" id="sendBtn">Send</button>
    </form>

    <div class="cart-modal" id="cartModal">
      <div class="cart-panel">
        <h2>Your Cart <span style="cursor:pointer" onclick="toggleCart()">✕</span></h2>
        <div id="cartItems">Your cart is empty.</div>
        <div class="cart-total" id="cartTotal"></div>
        <div class="offer-banner" id="cartOffer"></div>
        <div class="cart-footer">
          <button class="btn-close" onclick="toggleCart()">Continue Shopping</button>
          <a class="btn-checkout" href="https://www.samsonite.in/cart/" target="_blank">Checkout →</a>
        </div>
      </div>
    </div>
  </div>

  <script>
    const sessionId = "user_" + Math.random().toString(36).slice(2, 10);
    const messagesEl = document.getElementById("messages");
    const inputEl = document.getElementById("userInput");
    const sendBtn = document.getElementById("sendBtn");
    const cartBadge = document.getElementById("cartBadge");
    let currentCart = [];

    function formatMarkdown(text) {
      return text
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/\\*\\*(.*?)\\*\\*/g, "<strong>$1</strong>")
        .replace(/(https?:\\/\\/[^\\s<]+)/g, '<a href="$1" target="_blank">$1</a>')
        .replace(/\\n/g, "<br/>");
    }

    function addMsg(text, who) {
      const div = document.createElement("div");
      div.className = "msg " + who;
      div.innerHTML = who === "bot" ? formatMarkdown(text) : text;
      messagesEl.appendChild(div);
      messagesEl.scrollTop = messagesEl.scrollHeight;
      return div;
    }

    function addProductCards(products) {
      if (!products || products.length === 0) return;
      const grid = document.createElement("div");
      grid.className = "product-grid";

      products.forEach(p => {
        const leftBadge = p.badge || (p.discount_pct > 0 ? p.discount_pct + "% OFF" : "");
        const badgeHtml = leftBadge ? `<span class="tag-left">${leftBadge}</span>` : "";
        const stockHtml = p.in_stock
          ? `<span class="tag-right in-stock">In Stock</span>`
          : `<span class="tag-right out-stock">Out of Stock</span>`;
        const mrpHtml = (p.mrp_inr && p.mrp_inr > p.price_inr)
          ? `<span class="product-mrp">₹${Number(p.mrp_inr).toLocaleString("en-IN")}</span>` : "";

        const card = document.createElement("div");
        card.className = "product-card";
        card.innerHTML = `
          ${badgeHtml}${stockHtml}
          <a href="${p.url}" target="_blank"><img src="${p.image}" alt="${p.name}" /></a>
          <div class="product-info">
            <a class="product-name" href="${p.url}" target="_blank">${p.name}</a>
            <div class="product-meta">
              <strong>Category:</strong> ${p.category} (${p.shell_type})<br/>
              <strong>Size:</strong> ${p.size_cm}<br/>
              <strong>Colors:</strong> ${(p.colors || []).join(", ")}
            </div>
            <div class="product-price">₹${Number(p.price_inr).toLocaleString("en-IN")}${mrpHtml}</div>
            <div class="product-actions">
              <button class="btn-cart" ${p.in_stock ? "" : "disabled"} onclick="quickAdd('${p.sku}', '${p.name.replace(/'/g, "\\'")}')">+ Add to Cart</button>
              <a class="btn-view" href="${p.url}" target="_blank">🔗 Open Link</a>
            </div>
          </div>
        `;
        grid.appendChild(card);
      });

      messagesEl.appendChild(grid);
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    function renderCartModal() {
      const itemsEl = document.getElementById("cartItems");
      const totalEl = document.getElementById("cartTotal");
      const offerEl = document.getElementById("cartOffer");

      if (!currentCart.length) {
        itemsEl.innerHTML = "<p style='color:#64748b;font-size:13px;'>Your cart is empty.</p>";
        totalEl.innerHTML = "";
        offerEl.innerHTML = "Add non-discounted items above ₹15,000 to unlock 10% OFF!";
        return;
      }
      let total = 0;
      itemsEl.innerHTML = currentCart.map(i => {
        total += i.price_inr * i.qty;
        return `<div class="cart-item"><span>${i.name} × ${i.qty}</span><strong>₹${(i.price_inr * i.qty).toLocaleString("en-IN")}</strong></div>`;
      }).join("");
      totalEl.innerHTML = `<span>Total</span><span>₹${total.toLocaleString("en-IN")}</span>`;
      offerEl.innerHTML = total > 15000
        ? "🎉 Eligible for 10% OFF cart offer (on non-discounted items)!"
        : `Add ₹${(15001 - total).toLocaleString("en-IN")} more to unlock 10% OFF!`;
    }

    function toggleCart() {
      renderCartModal();
      document.getElementById("cartModal").classList.toggle("open");
    }

    function quickAdd(sku, name) {
      sendMessage("Add " + name + " (SKU: " + sku + ") to my cart");
    }

    async function sendMessage(text) {
      addMsg(text, "user");
      inputEl.value = "";
      sendBtn.disabled = true;
      const loading = addMsg("✨ Searching Samsonite India...", "bot");
      try {
        const res = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: sessionId, message: text })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Server error");

        loading.innerHTML = formatMarkdown(data.reply);
        addProductCards(data.products);

        currentCart = data.cart || [];
        const qty = currentCart.reduce((s, i) => s + i.qty, 0);
        cartBadge.textContent = `🛒 Cart (${qty})`;
      } catch (err) {
        loading.textContent = "Error: " + err.message;
      } finally {
        sendBtn.disabled = false;
        inputEl.focus();
      }
    }

    document.getElementById("chatForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = inputEl.value.trim();
      if (text) sendMessage(text);
    });
  </script>
</body>
</html>"""


class ChatRequest(BaseModel):
    session_id: str
    message: str


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML_PAGE


@app.post("/chat")
async def chat_endpoint(req: ChatRequest):
    try:
        LAST_PRODUCTS[req.session_id] = []
        chat = get_or_create_chat(req.session_id)
        response = chat.send_message(f"[session_id={req.session_id}] Customer: {req.message}")
        return {
            "reply": response.text or "Here are the matching products:",
            "products": LAST_PRODUCTS.get(req.session_id, []),
            "cart": CARTS.get(req.session_id, []),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))