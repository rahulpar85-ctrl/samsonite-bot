import hashlib
import json
import math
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

API_KEY = os.environ.get("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
client = genai.Client(api_key=API_KEY)

BASE_URL = "https://www.samsonite.in"
CATALOG_FILE = "catalog.json"
EMBED_CACHE_FILE = "catalog_embeddings.json"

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
# 1. Complete Website Info (Support, Company, Account, Legal)
# ---------------------------------------------------------
STORE_INFO = {
    "official_website": "https://www.samsonite.in/",
    "fake_website_alert": (
        "ALERT: www.samsonite.in is the ONLY official Samsonite website in India. "
        "Beware of fake websites and fraudulent discount claims."
    ),
    "why_shop_with_us": {
        "official_website": "The largest online selection of official Samsonite luggage, backpacks, bags, and travel accessories.",
        "standard_delivery": "Standard delivery within 5 working days across India.",
        "secure_payment": "Secure Socket Layer (SSL) encryption makes every transaction safe and reliable.",
        "full_collection": "One-stop shop for exploring the complete Samsonite collection online.",
    },
    "categories": [
        "New Arrivals",
        "Luggage (Hard & Soft, Cabin, Medium, Large, Trunks)",
        "Backpacks (Laptop & Business Travel)",
        "Bags (Duffle Bags, Wheeled Duffles, Everyday Bags)",
        "Accessories (Wash Bags, Luggage Covers, Travel Essentials)",
        "Personalisation",
        "Special Editions (Harry Potter x Samsonite)",
    ],
    "offers_and_discounts": [
        "10% OFF Cart Offer: Shop for more than ₹15,000 and get 10% off the bill value (valid on samsonite.in only; not applicable on already-discounted items; no partial returns; cannot be clubbed with other coupons).",
        "Loyalty Program (Ultima): Flat 5% discount on non-discounted products.",
        "Instant Markdowns: Up to 20% off on select items.",
        "Free Shipping: Free shipping on all orders (*T&C apply).",
    ],
    "support_and_faqs": {
        "delivery_and_shipping": "Free shipping on all orders (*T&C apply). Standard delivery within 5 working days.",
        "returns_and_exchanges": (
            "7-day return policy for unused domestic orders in original packaging with tags & invoice. "
            "Free courier pickup; refunds processed in 10–15 working days. Exchanges are not available on website orders."
        ),
        "warranty": "Official Samsonite global/limited warranty applies (varies by collection, e.g., 1 to 10 years). Email service@samsonite.com for warranty or repair assistance.",
        "contact_us": {
            "phone": "+91 9370954059 (Monday to Sunday, 10:00 AM – 9:00 PM)",
            "warranty_and_service_email": "service@samsonite.com",
            "order_tracking_and_returns_email": "ecomservice.in@samsonite.com",
            "corporate_and_bulk_orders_email": "CorporateSales.India@samsonite.com",
            "registered_address": "Samsonite South Asia Pvt. Ltd., Gat No. 159 to 163, Gonde, Nashik - 422403, Maharashtra",
            "corporate_office": "402 Ackruti Star, Central Road, MIDC, Andheri (East), Mumbai - 400093, Maharashtra",
        },
        "fake_website_alert": "Only trust www.samsonite.in for official online purchases in India.",
    },
    "our_company": {
        "about_samsonite": "Global leader in travel luggage, backpacks, bags, and accessories since 1910, focused on durability, innovation, and style.",
        "careers": "Explore job openings and career opportunities under 'Careers' in the Samsonite India website footer.",
        "investor_relations": "Corporate and investor information is available via the 'Investor Relations' section on samsonite.in.",
        "store_and_service_centre_locator": "Find authorized Samsonite retail stores and repair service centres across India using the Store & Service Centre Locator on samsonite.in.",
        "sustainability": "Samsonite's 'Our Responsible Journey' focuses on recycled materials (such as Recyclex PET fabrics), product longevity, and repairability.",
    },
    "account": {
        "sign_in_and_register": "Create an account or log in on samsonite.in to manage orders, wishlists, and faster checkout.",
        "track_order": "Track your shipment anytime via the 'Track Order' link on samsonite.in or email ecomservice.in@samsonite.com.",
        "loyalty_program": "Join the Samsonite Loyalty Program (Ultima) for member perks and flat 5% off non-discounted items.",
        "mailing_list": "Subscribe to the Samsonite India newsletter on the website to get updates on new arrivals and exclusive promotions.",
    },
    "follow_us": {
        "social_channels": ["Facebook", "Instagram", "X (Twitter)", "YouTube", "LinkedIn"],
        "hashtag": "#Samsonite",
        "samsonite_journals": [
            "Lightweight Travel",
            "Backpacks for Business Professionals",
            "The Art of Packing",
            "The Best Bags for Every Travel Need",
            "Your Business Look & Your Backpack Look",
        ],
    },
    "legal_and_policies": {
        "available_pages": [
            "Terms and Conditions",
            "Privacy Policy",
            "Personal Information Collection Statement",
            "Site Map",
        ],
        "copyright": "Copyright © 2026 Samsonite IP Holdings S.àr.l. All rights reserved.",
    },
}

# ---------------------------------------------------------
# 2. Fallback Catalog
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
SEARCH_STATE: dict[str, dict] = {}
LAST_PRODUCTS: dict[str, list[dict]] = {}
LAST_RELATED: dict[str, list[dict]] = {}

FILLER_WORDS = {
    "range", "collection", "series", "edition", "bag", "bags", "luggage",
    "show", "me", "the", "all", "products", "product", "for", "with", "and",
}

INTENT_SYNONYMS = {
    "cabin": ["55", "55/20", "carry-on", "carry on", "small", "domestic", "overhead", "short trip"],
    "medium": ["66", "67", "68", "69", "check-in", "week", "5-day", "7-day"],
    "large": ["75", "76", "77", "78", "79", "81", "82", "trunk", "international", "family", "long trip"],
    "hard": ["polycarbonate", "shell", "durable", "tough", "rough", "impact", "spinner", "unbreakable"],
    "soft": ["fabric", "lightweight", "flexible", "expandable", "recyclex"],
    "work": ["laptop", "office", "business", "commute", "sleeve", "bailhandle", "crossover", "overnight"],
    "gift": ["harry potter", "limited", "special", "collector", "potterhead", "tag", "strap"],
    "sale": ["discount", "off", "deal", "markdown", "budget", "cheaper", "value"],
}

# ---------------------------------------------------------
# 3. Search Document & Hybrid Retrieval Index
# ---------------------------------------------------------
PRODUCT_INDEX: dict[str, dict] = {}
EMBEDDINGS_CACHE: dict[str, list[float]] = {}


def _price_tier(price_inr: int) -> str:
    if price_inr <= 0:
        return "unknown"
    if price_inr < 6000:
        return "budget entry value"
    if price_inr < 15000:
        return "mid-range everyday"
    if price_inr < 28000:
        return "premium check-in"
    return "luxury flagship"


def _build_search_text(item: dict) -> str:
    name = item.get("name", "")
    cat = item.get("category", "")
    shell = item.get("shell_type", "")
    size_cm = item.get("size_cm", "")
    colors = ", ".join(item.get("colors", []))
    features = ", ".join(item.get("features", []))
    price = int(item.get("price_inr") or 0)
    disc = int(item.get("discount_pct") or 0)
    tier = _price_tier(price)

    use_cases = []
    nl = f"{name} {cat} {size_cm} {features}".lower()
    if any(k in nl for k in ["55", "cabin", "small"]):
        use_cases.append("domestic flights carry-on short trip weekend")
    if any(k in nl for k in ["66", "67", "68", "69", "medium"]):
        use_cases.append("medium check-in 4-7 day trip")
    if any(k in nl for k in ["75", "77", "78", "79", "81", "trunk", "large"]):
        use_cases.append("international long trip family packing")
    if any(k in nl for k in ["laptop", "lpt", "slv", "bailhandle", "crossover", "biz2go", "evosight"]):
        use_cases.append("office commute work laptop business")
    if "harry potter" in nl:
        use_cases.append("gift collector wizarding fan limited edition")
    if disc > 0:
        use_cases.append("discounted sale deal offer savings")

    return (
        f"{name} | SKU {item.get('sku', '')} | Category {cat} | Shell {shell} | "
        f"Size {size_cm} | Price INR {price} ({tier}) | Discount {disc}% | "
        f"Colors {colors} | Features {features} | Use cases {' '.join(use_cases)}"
    )


def _doc_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _load_embeddings_cache() -> None:
    global EMBEDDINGS_CACHE
    if os.path.exists(EMBED_CACHE_FILE):
        try:
            with open(EMBED_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    EMBEDDINGS_CACHE = data
        except Exception:
            EMBEDDINGS_CACHE = {}


def rebuild_search_index(compute_embeddings: bool = True) -> None:
    global PRODUCT_INDEX
    _load_embeddings_cache()
    new_index: dict[str, dict] = {}
    missing_texts: list[tuple[str, str]] = []

    for item in CATALOG:
        sku = str(item.get("sku") or item.get("url") or "")
        text = _build_search_text(item)
        tokens = set(re.findall(r"[a-z0-9]+", text.lower()))
        cache_key = f"{sku}:{_doc_hash(text)}"
        new_index[sku] = {"item": item, "text": text, "tokens": tokens, "cache_key": cache_key}
        if cache_key not in EMBEDDINGS_CACHE:
            missing_texts.append((cache_key, text))

    if compute_embeddings and missing_texts:
        # Cap per-request embedding batch so startup/sync stays fast
        batch = missing_texts[:80]
        try:
            res = client.models.embed_content(
                model="text-embedding-004",
                contents=[t for _, t in batch],
            )
            vectors = getattr(res, "embeddings", None) or []
            for (k, _), emb in zip(batch, vectors):
                vals = getattr(emb, "values", None)
                if vals:
                    EMBEDDINGS_CACHE[k] = list(vals)
            with open(EMBED_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(EMBEDDINGS_CACHE, f)
        except Exception:
            pass

    PRODUCT_INDEX = new_index


rebuild_search_index(compute_embeddings=False)


# ---------------------------------------------------------
# 4. Built-in Website Crawler (Fallback Sync)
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
        rebuild_search_index(compute_embeddings=True)
    return len(CATALOG)


# ---------------------------------------------------------
# 5. Dynamic Retrieval Tools for Gemini
# ---------------------------------------------------------
def _norm_cat(cat: Optional[str]) -> Optional[str]:
    if not cat:
        return None
    c = cat.strip().lower()
    if "duff" in c or "bag" in c:
        return "duffle"
    if "back" in c or "laptop" in c:
        return "backpack"
    if "acc" in c or "cover" in c or "wash" in c or "sleeve" in c or "tag" in c:
        return "accessories"
    if "lug" in c or "suit" in c or "trolley" in c or "spinner" in c or "trunk" in c:
        return "luggage"
    return c


def _expand_query_tokens(query_text: str, semantic_queries: Optional[list[str]]) -> set[str]:
    phrases = [query_text or ""] + list(semantic_queries or [])
    raw_tokens = set()
    for phrase in phrases:
        for tok in re.findall(r"[a-z0-9]+", phrase.lower()):
            if tok not in FILLER_WORDS and len(tok) > 1:
                raw_tokens.add(tok)
    expanded = set(raw_tokens)
    for tok in list(raw_tokens):
        for group_key, synonyms in INTENT_SYNONYMS.items():
            if tok == group_key or tok in synonyms:
                expanded.add(group_key)
                for s in synonyms:
                    expanded.update(re.findall(r"[a-z0-9]+", s.lower()))
    return expanded


def _embed_query(text: str) -> Optional[list[float]]:
    if not text.strip():
        return None
    try:
        res = client.models.embed_content(model="text-embedding-004", contents=text)
        vectors = getattr(res, "embeddings", None) or []
        if vectors and getattr(vectors[0], "values", None):
            return list(vectors[0].values)
    except Exception:
        return None
    return None


def get_store_info(topic: Optional[str] = None) -> dict:
    """Get Samsonite India official store details: support/FAQs, shipping, returns, warranty, company info, account, social channels, offers, and legal policies."""
    return STORE_INFO


def search_products(
    session_id: str,
    category: Optional[str] = None,
    shell_type: Optional[str] = None,
    size_type: Optional[str] = None,
    color: Optional[str] = None,
    min_price_inr: Optional[int] = None,
    max_price_inr: Optional[int] = None,
    discounted_only: Optional[bool] = None,
    in_stock_only: Optional[bool] = None,
    keyword: Optional[str] = None,
    semantic_queries: Optional[list[str]] = None,
    refine_previous: Optional[bool] = False,
    sort_by: Optional[str] = None,
    limit: Optional[int] = None,
) -> dict:
    """Intent-aware product search over Samsonite India catalog. Combines session memory, expanded synonyms, optional embeddings, and ranked related picks."""
    prev = SEARCH_STATE.get(session_id, {}) if refine_previous else {}

    ncat = _norm_cat(category) if category is not None else prev.get("category")
    if category is not None and _norm_cat(category) != prev.get("category"):
        # Category switched: reset narrower shell/size unless explicitly re-supplied
        nshell = shell_type.strip().lower() if shell_type else None
        nsize = size_type.strip().lower() if size_type else None
    else:
        nshell = shell_type.strip().lower() if shell_type is not None else prev.get("shell_type")
        nsize = size_type.strip().lower() if size_type is not None else prev.get("size_type")

    ncolor = color.strip().lower() if color is not None else prev.get("color")
    nmin = min_price_inr if min_price_inr is not None else prev.get("min_price_inr")
    nmax = max_price_inr if max_price_inr is not None else prev.get("max_price_inr")
    ndisc = bool(discounted_only) if discounted_only is not None else bool(prev.get("discounted_only", False))
    nstock = bool(in_stock_only) if in_stock_only is not None else bool(prev.get("in_stock_only", False))

    query_summary = " ".join(filter(None, [keyword, ncat, nshell, nsize, ncolor] + list(semantic_queries or [])))
    query_tokens = _expand_query_tokens(query_summary, semantic_queries)
    query_vec = _embed_query(query_summary) if EMBEDDINGS_CACHE else None

    scored_exact: list[tuple[float, dict]] = []
    scored_all: list[tuple[float, dict]] = []

    for sku, entry in PRODUCT_INDEX.items():
        item = entry["item"]
        doc_tokens = entry["tokens"]
        price = int(item.get("price_inr") or 0)

        # Lexical overlap score
        overlap = len(query_tokens & doc_tokens)
        lex_score = overlap / max(1.0, math.sqrt(len(query_tokens) + 1.0))
        if keyword and keyword.lower() in item.get("name", "").lower():
            lex_score += 2.5

        # Semantic embedding similarity (when cached)
        emb_score = 0.0
        if query_vec:
            doc_vec = EMBEDDINGS_CACHE.get(entry["cache_key"])
            if doc_vec:
                emb_score = max(0.0, _cosine_sim(query_vec, doc_vec)) * 4.0

        # Soft facet boosts / penalties
        facet_score = 0.0
        hard_mismatch = False

        if ncat:
            if item.get("category") == ncat:
                facet_score += 2.0
            else:
                hard_mismatch = True

        if nshell:
            if item.get("shell_type") == nshell:
                facet_score += 1.2
            else:
                hard_mismatch = True

        if nsize:
            if nsize in item.get("size_type", "").lower() or nsize in item.get("size_cm", "").lower():
                facet_score += 1.2
            else:
                hard_mismatch = True

        if ncolor:
            if any(ncolor in c.lower() for c in item.get("colors", [])):
                facet_score += 1.0
            else:
                hard_mismatch = True

        if nmin is not None and price > 0 and price < nmin:
            hard_mismatch = True
        if nmax is not None and price > 0 and price > nmax:
            hard_mismatch = True
        if ndisc and int(item.get("discount_pct") or 0) <= 0:
            hard_mismatch = True
        if nstock and not item.get("in_stock", True):
            hard_mismatch = True

        total_score = lex_score + emb_score + facet_score
        if int(item.get("discount_pct") or 0) > 0 and (ndisc or "sale" in query_tokens or "deal" in query_tokens):
            total_score += 0.8

        scored_all.append((total_score, item))
        if not hard_mismatch:
            scored_exact.append((total_score, item))

    exact_match = len(scored_exact) > 0
    primary_pool = scored_exact if exact_match else scored_all

    if sort_by == "price_high":
        primary_pool.sort(key=lambda x: (int(x[1].get("price_inr") or 0), x[0]), reverse=True)
    elif sort_by == "price_low":
        primary_pool.sort(key=lambda x: (int(x[1].get("price_inr") or 0), -x[0]))
    else:
        primary_pool.sort(key=lambda x: x[0], reverse=True)

    results = [item for _, item in primary_pool]
    total_found = len(results)

    # Related alternatives: adjacent category/collection items not already in top results
    top_n = limit if (limit and limit > 0) else 8
    shown = results[:top_n]
    shown_skus = {p.get("sku") for p in shown}

    related: list[dict] = []
    if shown:
        anchor = shown[0]
        anchor_col = (anchor.get("collection") or "").split()[0].lower()
        anchor_price = int(anchor.get("price_inr") or 0)
        rel_scored = []
        for _, item in scored_all:
            if item.get("sku") in shown_skus:
                continue
            r_score = 0.0
            if anchor_col and anchor_col in item.get("name", "").lower():
                r_score += 3.0
            if item.get("category") == anchor.get("category"):
                r_score += 1.0
            p = int(item.get("price_inr") or 0)
            if anchor_price > 0 and p > 0:
                diff_ratio = abs(p - anchor_price) / anchor_price
                if diff_ratio <= 0.35:
                    r_score += 1.5
            rel_scored.append((r_score, item))
        rel_scored.sort(key=lambda x: x[0], reverse=True)
        related = [item for _, item in rel_scored[:4]]

    note = ""
    if not exact_match:
        note = "No strict filter match found; showing closest semantic matches and related options."

    SEARCH_STATE[session_id] = {
        "category": ncat,
        "shell_type": nshell,
        "size_type": nsize,
        "color": ncolor,
        "min_price_inr": nmin,
        "max_price_inr": nmax,
        "discounted_only": ndisc,
        "in_stock_only": nstock,
        "last_skus": [p.get("sku") for p in shown],
    }

    LAST_PRODUCTS[session_id] = shown
    LAST_RELATED[session_id] = related

    compact = [
        {
            "sku": p["sku"],
            "name": p["name"],
            "category": p["category"],
            "price_inr": p["price_inr"],
            "discount_pct": p["discount_pct"],
            "size_cm": p["size_cm"],
        }
        for p in shown[:15]
    ]
    compact_related = [
        {"sku": p["sku"], "name": p["name"], "category": p["category"], "price_inr": p["price_inr"]}
        for p in related
    ]
    return {
        "exact_match": exact_match,
        "total_found": total_found,
        "applied_filters": {
            "category": ncat,
            "shell_type": nshell,
            "size_type": nsize,
            "color": ncolor,
            "max_price_inr": nmax,
            "discounted_only": ndisc,
        },
        "note": note,
        "products": compact,
        "related_products": compact_related,
    }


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
    "1. For any product, trip scenario, gift idea, or follow-up refinement ('cheaper', 'in black', 'cabin version'), "
    "call `search_products(session_id=..., semantic_queries=[...], refine_previous=True/False)`. "
    "Include 2-4 intent phrases in `semantic_queries` capturing the user's underlying need. "
    "2. Only state prices, SKUs, discounts, or URLs returned by tools; never invent product specs. "
    "3. If `exact_match` is False, briefly note that no strict filter match existed and point to the closest options & related picks shown below. "
    "4. Call `get_store_info` for Support/FAQs, delivery, returns, warranty, contact info, fake website alerts, company info, careers, store locator, sustainability, account/track order, loyalty program, social channels, or legal policies. "
    "5. Keep text replies concise (1-2 sentences for product results) because cards render automatically below."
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
# 6. Samsonite India Official Theme UI
# ---------------------------------------------------------
HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Samsonite India | Official Assistant</title>
  <style>
    * { box-sizing: border-box; font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; }
    body {
      margin: 0; background: #141414; display: flex; justify-content: center;
      align-items: center; height: 100vh; padding: 12px; color: #111111;
    }
    .chat-box {
      width: 100%; max-width: 700px; height: 93vh; max-height: 830px;
      background: #ffffff; border: 1px solid #2b2b2b;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
      display: flex; flex-direction: column; overflow: hidden; position: relative;
    }
    .alert-strip {
      background: #000000; color: #d4d4d4; font-size: 10.5px; letter-spacing: 0.4px;
      text-align: center; padding: 6px 12px; border-bottom: 1px solid #262626;
    }
    .header {
      background: #1c1c1c; color: #ffffff; padding: 14px 18px;
      display: flex; justify-content: space-between; align-items: center; gap: 10px;
      border-bottom: 1px solid #333333;
    }
    .brand-logo { font-size: 19px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; }
    .brand-sub { font-size: 11px; color: #a3a3a3; letter-spacing: 0.6px; text-transform: uppercase; }
    .header-actions { display: flex; gap: 8px; align-items: center; }
    .sync-btn {
      background: transparent; color: #ffffff; border: 1px solid #525252;
      padding: 6px 11px; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;
      text-transform: uppercase; cursor: pointer;
    }
    .sync-btn:hover { background: #333333; border-color: #ffffff; }
    .cart-btn {
      background: #ffffff; color: #111111; border: 1px solid #ffffff; padding: 6px 12px;
      font-size: 11px; font-weight: 700; letter-spacing: 0.5px; text-transform: uppercase; cursor: pointer;
    }
    .chips-bar {
      display: flex; gap: 8px; padding: 10px 14px; overflow-x: auto;
      background: #f5f5f5; border-bottom: 1px solid #e5e5e5; scrollbar-width: none;
    }
    .chips-bar::-webkit-scrollbar { display: none; }
    .chip {
      flex-shrink: 0; border: 1px solid #d4d4d4; background: #ffffff; color: #1a1a1a;
      padding: 6px 12px; font-size: 11px; font-weight: 600; letter-spacing: 0.5px;
      text-transform: uppercase; cursor: pointer;
    }
    .chip:hover { background: #111111; color: #ffffff; border-color: #111111; }
    .messages {
      flex: 1; padding: 18px; overflow-y: auto; display: flex; flex-direction: column;
      gap: 14px; background: #fafafa;
    }
    .msg { max-width: 88%; padding: 12px 15px; font-size: 13.5px; line-height: 1.55; word-wrap: break-word; }
    .user { align-self: flex-end; background: #1c1c1c; color: #ffffff; }
    .bot { align-self: flex-start; background: #ffffff; color: #1a1a1a; border: 1px solid #e5e5e5; }
    .bot a { color: #111111; font-weight: 700; text-decoration: underline; }
    .section-label {
      font-size: 11px; font-weight: 700; letter-spacing: 0.7px; text-transform: uppercase;
      color: #525252; margin: 4px 0 -6px;
    }
    .product-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 14px; width: 100%; }
    .product-card {
      background: #ffffff; border: 1px solid #e5e5e5; display: flex; flex-direction: column; position: relative;
    }
    .product-card img { width: 100%; height: 155px; object-fit: contain; background: #ffffff; padding: 10px; display: block; }
    .tag-left {
      position: absolute; top: 8px; left: 8px; background: #b91c1c; color: #ffffff;
      font-size: 10px; font-weight: 700; letter-spacing: 0.5px; padding: 3px 7px; text-transform: uppercase;
    }
    .tag-right {
      position: absolute; top: 8px; right: 8px; font-size: 10px; font-weight: 600;
      padding: 3px 7px; background: #f5f5f5; color: #1a1a1a; border: 1px solid #d4d4d4; text-transform: uppercase;
    }
    .product-info { padding: 12px; display: flex; flex-direction: column; gap: 6px; flex: 1; border-top: 1px solid #f0f0f0; }
    .product-name { font-size: 12.5px; font-weight: 700; color: #111111; text-decoration: none; text-transform: uppercase; }
    .product-meta { font-size: 11.5px; color: #525252; line-height: 1.45; }
    .product-price { font-size: 14.5px; font-weight: 700; color: #111111; margin-top: 2px; }
    .product-mrp { font-size: 12px; color: #8c8c8c; text-decoration: line-through; margin-left: 6px; font-weight: 400; }
    .product-actions { display: flex; gap: 6px; margin-top: auto; padding-top: 8px; }
    .btn-cart {
      flex: 1; background: #1c1c1c; color: #ffffff; border: 1px solid #1c1c1c;
      padding: 8px 6px; font-size: 11px; text-transform: uppercase; cursor: pointer; font-weight: 600;
    }
    .btn-view {
      flex: 1; background: #ffffff; color: #111111; border: 1px solid #111111;
      text-decoration: none; padding: 8px 6px; font-size: 11px; text-transform: uppercase; font-weight: 600; text-align: center;
    }
    .input-bar { display: flex; padding: 12px 14px; border-top: 1px solid #e5e5e5; gap: 8px; background: #ffffff; }
    .input-bar input { flex: 1; padding: 11px 14px; border: 1px solid #cccccc; font-size: 13.5px; outline: none; }
    .input-bar button {
      background: #1c1c1c; color: #ffffff; border: none; padding: 0 22px;
      font-weight: 700; letter-spacing: 0.8px; text-transform: uppercase; cursor: pointer; font-size: 12px;
    }
    .cart-modal {
      display: none; position: absolute; inset: 0; background: rgba(0,0,0,0.65);
      justify-content: center; align-items: center; z-index: 20; padding: 16px;
    }
    .cart-modal.open { display: flex; }
    .cart-panel { background: #ffffff; width: 100%; max-width: 400px; padding: 20px; border: 1px solid #1c1c1c; }
    .cart-panel h2 { margin: 0 0 14px; font-size: 15px; text-transform: uppercase; display: flex; justify-content: space-between; }
    .cart-item { display: flex; justify-content: space-between; padding: 8px 0; border-bottom: 1px solid #f0f0f0; font-size: 13px; }
    .cart-total { font-size: 15px; font-weight: 700; margin-top: 12px; display: flex; justify-content: space-between; }
    .offer-banner { margin-top: 12px; padding: 9px 10px; font-size: 12px; background: #f5f5f5; border-left: 3px solid #111111; }
    .cart-footer { display: flex; gap: 8px; margin-top: 16px; }
    .btn-close { flex: 1; padding: 10px; border: 1px solid #111111; background: #ffffff; font-weight: 700; text-transform: uppercase; cursor: pointer; }
    .btn-checkout { flex: 1; padding: 10px; background: #1c1c1c; color: #ffffff; font-weight: 700; text-transform: uppercase; text-decoration: none; text-align: center; }
  </style>
</head>
<body>
  <div class="chat-box">
    <div class="alert-strip">OFFICIAL SAMSONITE INDIA ASSISTANT &bull; WWW.SAMSONITE.IN &bull; FREE SHIPPING ON ALL ORDERS</div>
    <div class="header">
      <div>
        <div class="brand-logo">Samsonite</div>
        <div class="brand-sub" id="catalogCount">Catalog: __COUNT__ Products</div>
      </div>
      <div class="header-actions">
        <button class="sync-btn" id="syncBtn" onclick="syncWebsite()">Sync Site</button>
        <button class="cart-btn" id="cartBadge" onclick="toggleCart()">Bag (0)</button>
      </div>
    </div>

    <div class="chips-bar">
      <button class="chip" onclick="sendMessage('Gift idea for a Harry Potter fan')">Harry Potter Gift</button>
      <button class="chip" onclick="sendMessage('Durable hard cabin bag for domestic flights')">Cabin Luggage</button>
      <button class="chip" onclick="sendMessage('Lightweight laptop backpack for daily office commute')">Office Backpack</button>
      <button class="chip" onclick="sendMessage('Show discounted products')">Offers & Sale</button>
      <button class="chip" onclick="sendMessage('Tell me about warranty, returns and shipping')">Support / FAQs</button>
      <button class="chip" onclick="sendMessage('How do I track my order or contact customer care?')">Track & Contact</button>
    </div>

    <div class="messages" id="messages">
      <div class="msg bot">Welcome to <strong>Samsonite India</strong>. Describe your trip, budget, gift idea, or follow up with refinements like <em>"cheaper option"</em> or <em>"in black"</em>.</div>
    </div>

    <form class="input-bar" id="chatForm">
      <input type="text" id="userInput" placeholder="Ask by trip need, size, budget, or collection..." required />
      <button type="submit" id="sendBtn">Send</button>
    </form>

    <div class="cart-modal" id="cartModal">
      <div class="cart-panel">
        <h2>Your Shopping Bag <span style="cursor:pointer" onclick="toggleCart()">✕</span></h2>
        <div id="cartItems">Your bag is empty.</div>
        <div class="cart-total" id="cartTotal"></div>
        <div class="offer-banner" id="cartOffer"></div>
        <div class="cart-footer">
          <button class="btn-close" onclick="toggleCart()">Continue</button>
          <a class="btn-checkout" href="https://www.samsonite.in/cart/" target="_blank">Checkout</a>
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

    function renderGrid(products, labelText) {
      if (!products || products.length === 0) return;
      if (labelText) {
        const lbl = document.createElement("div");
        lbl.className = "section-label";
        lbl.textContent = labelText;
        messagesEl.appendChild(lbl);
      }
      const grid = document.createElement("div");
      grid.className = "product-grid";

      products.forEach(p => {
        if (!p.image) return;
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
              <button class="btn-cart" onclick="quickAdd('${p.sku}', '${p.name.replace(/'/g, "\\'")}')">Add to Bag</button>
              <a class="btn-view" href="${p.url}" target="_blank">View Item</a>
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
      syncBtn.textContent = "Syncing...";
      const statusMsg = addMsg("Syncing catalog from samsonite.in... please wait.", "bot");
      try {
        const res = await fetch("/sync", { method: "POST" });
        const data = await res.json();
        catalogCount.textContent = `Catalog: ${data.total_products} Products`;
        statusMsg.innerHTML = `<strong>Sync complete.</strong> Loaded <strong>${data.total_products} products</strong>.`;
      } catch (err) {
        statusMsg.textContent = "Sync error: " + err.message;
      } finally {
        syncBtn.disabled = false;
        syncBtn.textContent = "Sync Site";
      }
    }

    function renderCartModal() {
      const itemsEl = document.getElementById("cartItems");
      const totalEl = document.getElementById("cartTotal");
      const offerEl = document.getElementById("cartOffer");
      if (!currentCart.length) {
        itemsEl.innerHTML = "<p style='color:#666;font-size:13px;'>Your bag is empty.</p>";
        totalEl.innerHTML = "";
        offerEl.innerHTML = "Shop above ₹15,000 (non-discounted items) for 10% OFF.";
        return;
      }
      let total = 0;
      itemsEl.innerHTML = currentCart.map(i => {
        total += i.price_inr * i.qty;
        return `<div class="cart-item"><span>${i.name} × ${i.qty}</span><strong>₹${(i.price_inr * i.qty).toLocaleString("en-IN")}</strong></div>`;
      }).join("");
      totalEl.innerHTML = `<span>Total</span><span>₹${total.toLocaleString("en-IN")}</span>`;
      offerEl.innerHTML = total > 15000
        ? "Eligible for 10% OFF cart offer (on non-discounted items)."
        : `Add ₹${(15001 - total).toLocaleString("en-IN")} more to unlock 10% OFF.`;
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
      const loading = addMsg("Finding best matches...", "bot");
      try {
        const res = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: sessionId, message: text })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Server error");

        loading.innerHTML = formatMarkdown(data.reply);
        renderGrid(data.products, "Best Matches");
        renderGrid(data.related_products, "Related Picks");

        currentCart = data.cart || [];
        const qty = currentCart.reduce((s, i) => s + i.qty, 0);
        cartBadge.textContent = `Bag (${qty})`;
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
        LAST_RELATED[req.session_id] = []
        chat = get_or_create_chat(req.session_id)
        response = chat.send_message(f"[session_id={req.session_id}] Customer: {req.message}")
        return {
            "reply": response.text or "Here are the matching products:",
            "products": LAST_PRODUCTS.get(req.session_id, []),
            "related_products": LAST_RELATED.get(req.session_id, []),
            "cart": CARTS.get(req.session_id, []),
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))