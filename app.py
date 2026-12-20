import json
import os
import re
import time
import traceback
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from google import genai
from google.genai import types

app = FastAPI(title="Samsonite India Shopping Assistant")

# Reads API key safely from Render / system environment variable
API_KEY = os.environ.get("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
client = genai.Client(api_key=API_KEY)

BASE_URL = "https://www.samsonite.in"
CATALOG_FILE = "catalog.json"

CATEGORY_PATHS = [
    ("luggage", "/luggage/"),
    ("backpack", "/backpacks/"),
    ("duffle", "/bags/"),
    ("accessories", "/accessories/"),
    ("new-arrivals", "/new-arrivals/"),
]

CRAWL_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}

# ---------------------------------------------------------
# 1. Store Info, Offers, Discounts & Policies
# ---------------------------------------------------------
STORE_INFO = {
    "official_website": "https://www.samsonite.in/",
    "categories": [
        "Luggage (Hard & Soft, Cabin, Medium, Large, Trunks)",
        "Backpacks (Laptop & Travel)",
        "Duffle Bags & Wheeled Duffles",
        "Accessories (Wash Bags, Luggage Covers)",
        "Special Editions (Harry Potter x Samsonite, Batman x Samsonite)",
    ],
    "offers_and_discounts": [
        "10% OFF Cart Offer: Shop for more than ₹15,000 and get 10% off the bill value (valid on samsonite.in only; not applicable on already-discounted items; no partial returns; cannot be clubbed with other coupons).",
        "Ultima Loyalty Program: Flat 5% discount on non-discounted products.",
        "Instant Markdowns: Up to 20% off on select items.",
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
# 2. Default Fallback Catalog (Replaced Automatically After Sync)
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
        "features": ["Harry Potter x Samsonite", "150 numbered bags worldwide", "10-Year Warranty"],
        "url": "https://www.samsonite.in/new-streamlite/sp55-20-fr-harry-potter/ss-164694-2724.html",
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
        "features": ["Hard shell", "20% Off", "Expandable", "USB port"],
        "url": "https://www.samsonite.in/samsonite/myton/spinner-55/20-exp/ss-135414-4804.html",
        "image": "https://images.unsplash.com/photo-1581553680321-4fffae59fccd?auto=format&fit=crop&w=400&q=80",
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
        "features": ["Shoe pouch", "15.6-inch laptop fit", "Lightweight"],
        "url": "https://www.samsonite.in/search?q=roadseeker+duffle",
        "image": "https://images.unsplash.com/photo-1590874103328-eac38a683ce7?auto=format&fit=crop&w=400&q=80",
    },
]

# Auto-load previously synced full catalog if catalog.json exists
if os.path.exists(CATALOG_FILE):
    try:
        with open(CATALOG_FILE, "r", encoding="utf-8") as f:
            loaded = json.load(f)
            if loaded:
                CATALOG = loaded
    except Exception:
        pass

CARTS: dict[str, list[dict]] = {}
SESSIONS: dict[str, object] = {}
LAST_PRODUCTS: dict[str, list[dict]] = {}
FILLER_WORDS = {"range", "collection", "series", "edition", "bag", "bags", "luggage", "show", "me", "the", "all", "products", "product"}


# ---------------------------------------------------------
# 3. Built-in Deep Website Crawler (All Categories & Pages)
# ---------------------------------------------------------
def _parse_price(text: str) -> int:
    if not text:
        return 0
    cleaned = re.sub(r"[^\d.]", "", text)
    try:
        return int(float(cleaned))
    except ValueError:
        return 0


def _infer_shell(name: str, category: str) -> str:
    n = name.lower()
    if any(k in n for k in ["soft", "fabric", "popsoda", "respark", "kenning", "duffle", "backpack"]):
        return "soft"
    if category in ("backpack", "duffle", "accessories"):
        return "soft"
    return "hard"


def _infer_size(name: str) -> tuple[str, str]:
    n = name.lower()
    if any(k in n for k in ["55/20", "55cm", "cabin", "small", " s "]):
        return "cabin", "55 cm (Cabin / Small)"
    if any(k in n for k in ["66/", "67/", "68/", "69/", "medium", " m "]):
        return "medium", "66-69 cm (Medium Check-in)"
    if any(k in n for k in ["75/", "76/", "77/", "78/", "81/", "82/", "large", "trunk", " xl"]):
        return "large", "75-82 cm (Large Check-in)"
    return "standard", "Standard"


def _extract_products_from_html(html: str, default_category: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    found = []
    tiles = soup.select(".product-tile, .product, [data-pid]")

    for tile in tiles:
        pid = tile.get("data-pid") or ""
        link_el = tile.select_one("a.link, a.thumb-link, .pdp-link a, a[href*='.html']")
        if not link_el:
            continue

        href = link_el.get("href", "")
        url = urljoin(BASE_URL, href)
        name_el = tile.select_one(".pdp-link a, .product-name, .tile-body a")
        name = (name_el.get_text(" ", strip=True) if name_el else link_el.get("title", "")).strip()
        if not name or len(name) < 3:
            continue

        img_el = tile.select_one("img.tile-image, img")
        img_url = ""
        if img_el:
            img_url = img_el.get("data-src") or img_el.get("src") or ""
            if img_url.startswith("/"):
                img_url = urljoin(BASE_URL, img_url)

        sale_el = tile.select_one(".sales .value, .price .sales, .value")
        mrp_el = tile.select_one(".strike-through .value, .list .value")
        price_inr = _parse_price(sale_el.get_text() if sale_el else "")
        mrp_inr = _parse_price(mrp_el.get_text() if mrp_el else "") or price_inr
        if price_inr == 0 and mrp_inr > 0:
            price_inr = mrp_inr

        discount_pct = round(((mrp_inr - price_inr) / mrp_inr) * 100) if mrp_inr > price_inr > 0 else 0

        swatches = tile.select(".swatch-circle, .color-attribute, [data-attr-value]")
        colors = []
        for sw in swatches:
            c = (sw.get("title") or sw.get("aria-label") or sw.get("data-attr-value") or "").strip()
            if c and c not in colors:
                colors.append(c)
        if not colors:
            colors = ["Multiple Colors"]

        cat = default_category
        nl = name.lower()
        if "duffle" in nl:
            cat = "duffle"
        elif "backpack" in nl:
            cat = "backpack"
        elif cat == "new-arrivals":
            cat = "luggage"

        size_type, size_cm = _infer_size(name)
        sku = pid or re.sub(r"[^A-Z0-9]+", "-", name.upper())[:24]

        found.append({
            "sku": sku,
            "name": name,
            "category": cat,
            "collection": name.split()[0].lower(),
            "shell_type": _infer_shell(name, cat),
            "size_type": size_type,
            "size_cm": size_cm,
            "price_inr": price_inr,
            "mrp_inr": mrp_inr,
            "discount_pct": discount_pct,
            "colors": colors[:5],
            "in_stock": True,
            "badge": f"{discount_pct}% OFF" if discount_pct > 0 else "",
            "features": [cat.title(), size_cm],
            "url": url,
            "image": img_url or "https://images.unsplash.com/photo-1565026057447-bc90a3dceb87?auto=format&fit=crop&w=400&q=80",
        })
    return found


def sync_full_website() -> int:
    global CATALOG
    session = requests.Session()
    session.headers.update(CRAWL_HEADERS)
    all_products: dict[str, dict] = {}

    for cat_name, path in CATEGORY_PATHS:
        start = 0
        page_size = 36
        while True:
            page_url = f"{BASE_URL}{path}?start={start}&sz={page_size}"
            try:
                resp = session.get(page_url, timeout=15)
                if resp.status_code != 200:
                    break
                items = _extract_products_from_html(resp.text, cat_name)
                new_count = 0
                for item in items:
                    if item["url"] not in all_products:
                        all_products[item["url"]] = item
                        new_count += 1
                if new_count == 0 or len(items) < page_size:
                    break
                start += page_size
                time.sleep(0.6)
            except Exception:
                break

    if all_products:
        CATALOG = list(all_products.values())
        with open(CATALOG_FILE, "w", encoding="utf-8") as f:
            json.dump(CATALOG, f, indent=2, ensure_ascii=False)
    return len(CATALOG)


# ---------------------------------------------------------
# 4. Tools for Gemini
# ---------------------------------------------------------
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
    """Search the full Samsonite India catalog. Returns matching product cards with images, prices, and links."""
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

    if not results:
        exact_match = False
        fallback = run_filter(use_price=False, use_color=False) or list(CATALOG)
        fallback.sort(key=lambda x: x["price_inr"])
        results = fallback[:4]
        note = "No exact match for that filter/budget. Showing the closest real Samsonite products instead."

    if sort_by == "price_high":
        results.sort(key=lambda x: x["price_inr"], reverse=True)
    elif sort_by == "price_low":
        results.sort(key=lambda x: x["price_inr"])

    total_found = len(results)
    if limit and limit > 0:
        results = results[:limit]

    LAST_PRODUCTS[session_id] = results
    compact = [
        {"sku": p["sku"], "name": p["name"], "price_inr": p["price_inr"], "discount_pct": p["discount_pct"], "size_cm": p["size_cm"]}
        for p in results[:20]
    ]
    return {"exact_match": exact_match, "total_found": total_found, "note": note, "products": compact}


def add_to_cart(session_id: str, sku: str, quantity: int = 1) -> dict:
    """Add an in-stock product to the customer's cart."""
    product = next((p for p in CATALOG if p["sku"].lower() == sku.lower()), None)
    if not product:
        return {"status": "error", "message": f"SKU '{sku}' not found."}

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
    "1. Call `search_products(session_id=...)` for any product, category, price, or collection request. "
    "2. If `exact_match` is False, politely mention there is no exact match and highlight the closest options shown below. "
    "3. Call `get_store_info` for offers, discounts, delivery, returns, or customer care. "
    "4. Keep your text reply short (1-2 sentences) because visual product cards with images, prices, and direct links appear automatically below your message."
)


def get_or_create_chat(session_id: str):
    if session_id not in SESSIONS:
        SESSIONS[session_id] = client.chats.create(
            model="gemini-2.5-flash",
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[get_store_info, search_products, add_to_cart],
                temperature=0.2,
            ),
        )
    return SESSIONS[session_id]


# ---------------------------------------------------------
# 5. Colorful & Interactive Chat UI (+ Sync Website Button)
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
      width: 100%; max-width: 660px; height: 92vh; max-height: 800px;
      background: #ffffff; border-radius: 20px;
      box-shadow: 0 24px 60px rgba(0,0,0,0.35);
      display: flex; flex-direction: column; overflow: hidden; position: relative;
    }
    .header {
      background: linear-gradient(90deg, #1d4ed8 0%, #4f46e5 55%, #7c3aed 100%);
      color: #fff; padding: 14px 18px; display: flex; justify-content: space-between; align-items: center; gap: 8px;
    }
    .header-left { display: flex; align-items: center; gap: 10px; }
    .avatar {
      width: 38px; height: 38px; border-radius: 12px; background: rgba(255,255,255,0.2);
      display: flex; align-items: center; justify-content: center; font-size: 20px;
    }
    .header h1 { margin: 0; font-size: 15.5px; font-weight: 700; }
    .header small { font-size: 11px; opacity: 0.9; }
    .header-actions { display: flex; gap: 8px; align-items: center; }
    .sync-btn {
      background: rgba(255,255,255,0.18); color: #fff; border: 1px solid rgba(255,255,255,0.35);
      padding: 6px 11px; border-radius: 999px; font-size: 12px; font-weight: 600; cursor: pointer;
    }
    .sync-btn:hover { background: rgba(255,255,255,0.3); }
    .cart-btn {
      background: #fbbf24; color: #111827; border: none; padding: 7px 13px;
      border-radius: 999px; font-size: 12px; font-weight: 700; cursor: pointer;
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

    .product-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 12px; width: 100%; }
    .product-card {
      background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden;
      display: flex; flex-direction: column; box-shadow: 0 6px 16px rgba(15,23,42,0.06); position: relative;
    }
    .product-card img { width: 100%; height: 145px; object-fit: contain; background: #ffffff; padding: 6px; display: block; }
    .tag-left {
      position: absolute; top: 8px; left: 8px; background: linear-gradient(90deg, #ef4444, #f97316);
      color: #fff; font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
    }
    .tag-right {
      position: absolute; top: 8px; right: 8px; font-size: 10.5px; font-weight: 700; padding: 3px 8px; border-radius: 999px;
      background: #dcfce7; color: #166534;
    }

    .product-info { padding: 11px; display: flex; flex-direction: column; gap: 5px; flex: 1; border-top: 1px solid #f1f5f9; }
    .product-name { font-size: 13px; font-weight: 700; color: #0f172a; text-decoration: none; }
    .product-name:hover { color: #4f46e5; text-decoration: underline; }
    .product-meta { font-size: 11.5px; color: #475569; line-height: 1.4; }
    .product-price { font-size: 15px; font-weight: 800; color: #4f46e5; margin-top: 2px; }
    .product-mrp { font-size: 12px; color: #94a3b8; text-decoration: line-through; margin-left: 6px; font-weight: 500; }
    .product-actions { display: flex; gap: 6px; margin-top: auto; padding-top: 8px; }
    .btn-cart {
      flex: 1; background: linear-gradient(90deg, #1d4ed8, #4f46e5); color: #fff;
      border: none; padding: 7px 8px; border-radius: 8px; font-size: 11.5px; cursor: pointer; font-weight: 600;
    }
    .btn-view {
      flex: 1; background: #eef2ff; color: #3730a3; text-decoration: none; padding: 7px 8px;
      border-radius: 8px; font-size: 11.5px; font-weight: 700; text-align: center;
    }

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
          <small id="catalogCount">Loaded: __COUNT__ products</small>
        </div>
      </div>
      <div class="header-actions">
        <button class="sync-btn" id="syncBtn" onclick="syncWebsite()">🔄 Sync Site</button>
        <button class="cart-btn" id="cartBadge" onclick="toggleCart()">🛒 Cart (0)</button>
      </div>
    </div>

    <div class="chips-bar">
      <button class="chip hp" onclick="sendMessage('Show me Harry Potter range')">⚡ Harry Potter</button>
      <button class="chip" onclick="sendMessage('Show all hard luggage')">🧳 Hard Luggage</button>
      <button class="chip" onclick="sendMessage('Show all soft luggage')">👜 Soft Luggage</button>
      <button class="chip" onclick="sendMessage('Show all backpacks')">🎒 Backpacks</button>
      <button class="chip" onclick="sendMessage('Show all duffle bags')">🏋️ Duffles</button>
      <button class="chip" onclick="sendMessage('Show discounted products')">🔥 Discounts</button>
      <button class="chip" onclick="sendMessage('What offers and return policy do you have?')">🎁 Offers</button>
      <button class="chip" onclick="sendMessage('Show all products')">📦 Show All</button>
    </div>

    <div class="messages" id="messages">
      <div class="msg bot">👋 Welcome to <strong>Samsonite India</strong>! Click <strong>🔄 Sync Site</strong> in the top bar anytime to pull every product from all pages of <strong>samsonite.in</strong>, then ask me anything!</div>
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
    const syncBtn = document.getElementById("syncBtn");
    const catalogCount = document.getElementById("catalogCount");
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
        const mrpHtml = (p.mrp_inr && p.mrp_inr > p.price_inr)
          ? `<span class="product-mrp">₹${Number(p.mrp_inr).toLocaleString("en-IN")}</span>` : "";
        const priceText = p.price_inr > 0 ? `₹${Number(p.price_inr).toLocaleString("en-IN")}${mrpHtml}` : "Check Price";

        const card = document.createElement("div");
        card.className = "product-card";
        card.innerHTML = `
          ${badgeHtml}<span class="tag-right">In Stock</span>
          <a href="${p.url}" target="_blank"><img src="${p.image}" alt="${p.name}" /></a>
          <div class="product-info">
            <a class="product-name" href="${p.url}" target="_blank">${p.name}</a>
            <div class="product-meta">
              <strong>Category:</strong> ${p.category} (${p.shell_type})<br/>
              <strong>Size:</strong> ${p.size_cm}<br/>
              <strong>Colors:</strong> ${(p.colors || []).join(", ")}
            </div>
            <div class="product-price">${priceText}</div>
            <div class="product-actions">
              <button class="btn-cart" onclick="quickAdd('${p.sku}', '${p.name.replace(/'/g, "\\'")}')">+ Add to Cart</button>
              <a class="btn-view" href="${p.url}" target="_blank">🔗 Open Link</a>
            </div>
          </div>
        `;
        grid.appendChild(card);
      });

      messagesEl.appendChild(grid);
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }

    async function syncWebsite() {
      syncBtn.disabled = true;
      syncBtn.textContent = "⏳ Syncing...";
      const statusMsg = addMsg("🔄 Crawling all categories & pages on samsonite.in... please wait ~15–30 seconds.", "bot");
      try {
        const res = await fetch("/sync", { method: "POST" });
        const data = await res.json();
        catalogCount.textContent = `Loaded: ${data.total_products} products`;
        statusMsg.innerHTML = `✅ <strong>Sync complete!</strong> Loaded <strong>${data.total_products} products</strong> from samsonite.in. Ask me for any category or product now!`;
      } catch (err) {
        statusMsg.textContent = "Sync error: " + err.message;
      } finally {
        syncBtn.disabled = false;
        syncBtn.textContent = "🔄 Sync Site";
      }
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
    return HTML_PAGE.replace("__COUNT__", str(len(CATALOG)))


@app.post("/sync")
async def sync_endpoint():
    count = sync_full_website()
    return {"status": "ok", "total_products": count}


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
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))