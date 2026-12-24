import base64
import json
import math
import os
import re
import threading
import time
import traceback
import urllib.request
from typing import Optional
from urllib.parse import urljoin, urlparse

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from google import genai
from google.genai import types
from pydantic import BaseModel
from rapidfuzz import fuzz

app = FastAPI(title="Samsonite India Interactive Assistant")

API_KEY = os.environ.get("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
MODEL_NAME = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
EMBED_MODEL = os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-001")
client = genai.Client(api_key=API_KEY)

CATALOG_LOCK = threading.Lock()
SYNC_STATE = {
    "status": "idle",
    "last_sync": None,
    "added_count": 0,
    "total_items": 0,
    "message": "Ready",
}

BAD_LABELS = {
    "", "service & warranty", "warranty", "policy", "terms",
    "specifications", "features", "samsonite", "null", "none",
}


def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def _clean_color(val: Optional[str]) -> str:
    s = (val or "").strip()
    if (
        len(s) <= 1
        or s.upper() in {"S", "M", "L", "XL", "XS", "NA", "N/A", "POLICY"}
        or re.fullmatch(r"\d+|\d+\s*cm", s, flags=re.I)
    ):
        return ""
    return s


def _clean_price(val) -> int:
    try:
        n = int(float(str(val or 0).replace(",", "").replace("₹", "").strip()))
        return n if n > 0 else 0
    except Exception:
        return 0


def _strip_ss(s: str) -> str:
    return re.sub(r"^ss-", "", (s or "").strip().lower())


def _clean_reply_text(text: str) -> str:
    cleaned = str(text or "").replace("```", "").replace("`", "").replace("**", "")
    cleaned = re.sub(r"^\s*\*\s+", "- ", cleaned, flags=re.M)
    cleaned = re.sub(r"https?://\S+", "", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _derive_collection(raw: dict, url: str, brand_line: str) -> str:
    col = _clean_text(str(raw.get("collection") or "")).split(",")[0].strip()
    if col and col.lower() not in BAD_LABELS:
        return col.upper()

    m = re.search(r"/(?:samsonite|samsonite-black-label|samsonite-red)/([^/]+)/", url, flags=re.I)
    if m:
        derived = m.group(1).replace("-", " ").strip().upper()
        if derived.lower() not in BAD_LABELS:
            return derived

    parts = [p for p in urlparse(url).path.split("/") if p and not p.lower().endswith(".html")]
    for p in parts:
        if p.lower() not in {"samsonite", "samsonite-black-label", "samsonite-red"}:
            derived = p.replace("-", " ").strip().upper()
            if derived.lower() not in BAD_LABELS:
                return derived

    return brand_line.upper() if brand_line.lower() not in BAD_LABELS else "SAMSONITE"


def _normalize_product_record(raw: dict) -> dict:
    """Normalize a scraped product record so names, collections, prices, SKUs, and specs are clean."""
    url = str(raw.get("url") or "").strip()
    sku_off = str(raw.get("sku_official") or "").strip()
    sku = str(raw.get("sku") or sku_off or "").strip()

    brand_line = _clean_text(str(raw.get("brand_line") or "Samsonite"))
    if brand_line.lower() in {"service & warranty", "warranty", "null", "none", ""}:
        brand_line = "Samsonite"

    collection = _derive_collection(raw, url, brand_line)

    slug_name = ""
    if url:
        m_col = re.search(r"/samsonite/[^/]+/([^/]+)/ss-", url, flags=re.I)
        if m_col:
            slug_name = m_col.group(1).replace("-", " ").title()
        else:
            slug = url.rstrip("/").split("/")[-1].replace(".html", "")
            slug = re.sub(r"^ss-[a-z0-9-]+$", "", slug, flags=re.I)
            if not slug and "/samsonite/" in url:
                parts = [
                    p for p in url.split("/")
                    if p and not p.startswith("ss-") and p not in ("https:", "", "www.samsonite.in", "samsonite")
                ]
                if parts:
                    slug_name = parts[-1].replace("-", " ").title()
            elif slug:
                slug_name = slug.replace("-", " ").title()

    raw_name = _clean_text(str(raw.get("name") or "")).split(",")[0].strip()
    if raw_name.lower() in BAD_LABELS:
        name = slug_name or sku_off or sku or "Samsonite Product"
    else:
        name = raw_name

    price = _clean_price(raw.get("price_inr"))
    mrp = _clean_price(raw.get("mrp_inr"))
    specs = raw.get("specs") if isinstance(raw.get("specs"), dict) else {}

    # Clear known 45000 carousel fallback on non-Streamlite items
    is_streamlite = "streamlite" in f"{collection} {name} {url}".lower() or _strip_ss(sku) == "164694-2724"
    if price == 45000 and not is_streamlite:
        price = 0
        if mrp == 45000:
            mrp = 0

    if mrp and price and mrp < price:
        mrp = price
    discount = raw.get("discount_pct")
    try:
        discount_pct = int(discount) if discount is not None else 0
    except Exception:
        discount_pct = 0
    if mrp > price > 0 and discount_pct <= 0:
        discount_pct = round(((mrp - price) / mrp) * 100)

    size_cm = _clean_text(str(raw.get("size_cm") or raw.get("dimension") or specs.get("dimension") or specs.get("dimensions") or ""))
    volume = _clean_text(str(raw.get("volume") or specs.get("volume") or ""))
    weight = _clean_text(str(raw.get("weight") or specs.get("weight") or ""))
    material = _clean_text(str(raw.get("material") or specs.get("material") or ""))
    warranty = _clean_text(str(raw.get("warranty") or specs.get("warranty") or ""))
    if warranty.lower() in {"policy", "terms"}:
        warranty = "Official Samsonite Warranty"

    sizes_raw = raw.get("sizes_available")
    sizes = [str(s).strip() for s in sizes_raw if str(s).strip()] if isinstance(sizes_raw, list) else []
    if any(k in name.lower() for k in ("28", "79", "large")) and "55 cm" in [s.lower() for s in sizes]:
        sizes = [s for s in sizes if s.lower() != "55 cm"]

    colors_raw = raw.get("colors_available")
    colors = []
    if isinstance(colors_raw, list):
        for c in colors_raw:
            cc = _clean_color(str(c))
            if cc and cc not in colors:
                colors.append(cc)
    color = _clean_color(raw.get("color")) or (colors[0] if colors else "")
    if color and color not in colors:
        colors.insert(0, color)

    img = str(raw.get("image") or "").strip()
    if img and not img.startswith("http"):
        img = urljoin("[https://www.samsonite.in/](https://www.samsonite.in/)", img)

    cat = _clean_text(str(raw.get("category") or "luggage")).lower()
    full_name = name if collection.lower() in name.lower() else f"{collection} {name}".strip()

    return {
        "sku": sku,
        "sku_official": sku_off or sku,
        "brand_line": brand_line,
        "collection": collection,
        "category": cat,
        "name": name,
        "full_name": full_name,
        "color": color,
        "colors_available": colors,
        "material": material,
        "shell_type": _clean_text(str(raw.get("shell_type") or "")),
        "sizes_available": sizes,
        "size_cm": size_cm,
        "volume": volume,
        "weight": weight,
        "warranty": warranty,
        "price_inr": price,
        "mrp_inr": mrp or price,
        "discount_pct": discount_pct,
        "personalisation_available": bool(raw.get("personalisation_available", False)),
        "in_stock": bool(raw.get("in_stock", True)),
        "description": _clean_text(str(raw.get("description") or ""))[:600],
        "specs": specs,
        "url": url,
        "image": img,
    }


def _load_catalog() -> list[dict]:
    """Load product catalog list from catalog.json (preferred) or products_catalog.json."""
    for path in (os.environ.get("CATALOG_FILE", "catalog.json"), "products_catalog.json"):
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    rows = [_normalize_product_record(x) for x in data if isinstance(x, dict)]
                    seen = set()
                    deduped = []
                    for r in rows:
                        key = (r.get("url") or r.get("sku_official") or r.get("sku") or r.get("name")).lower()
                        if key and key not in seen:
                            seen.add(key)
                            deduped.append(r)
                    return deduped
            except Exception:
                continue
    return []


def _save_catalog(rows: list[dict]) -> None:
    for path in (os.environ.get("CATALOG_FILE", "catalog.json"), "products_catalog.json"):
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(rows, f, indent=2, ensure_ascii=False)
        except Exception:
            pass


def _load_vectors() -> dict[str, list[float]]:
    for path in (os.environ.get("EMBEDDINGS_FILE", "catalog_hf_embeddings.json"),):
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return {str(k): [float(v) for v in vals] for k, vals in data.items() if isinstance(vals, list)}
            except Exception:
                continue
    return {}


CATALOG: list[dict] = _load_catalog()
VECTOR_INDEX: dict[str, list[float]] = _load_vectors()
SYNC_STATE["total_items"] = len(CATALOG)

SITE_INFO_FILE = os.environ.get("SITE_INFO_FILE", "site_info.json")
STORE_INFO: dict = {
    "official_website": "[https://www.samsonite.in/](https://www.samsonite.in/)",
    "fake_website_alert": "ALERT: www.samsonite.in is the only official Samsonite website in India.",
    "shipping": "Free shipping on eligible orders (*T&C apply). Standard delivery is typically within 5 working days after confirmation.",
    "returns_and_exchanges": "7-day domestic return policy for unused/damaged items in original packaging with tags, invoice, and guarantee card. Direct exchanges are not supported for online orders.",
    "refunds": "Online-paid refunds typically take 10-15 working days after warehouse receipt and quality check.",
    "warranty": "Official Samsonite warranty applies by collection (including global/limited warranty and WeCare terms on eligible lines).",
    "promo_terms": {"cart_threshold_inr": 15000, "summary": "Excludes already-discounted items; cannot be clubbed with other vouchers."},
    "support": {
        "phone": "+91 9370954059",
        "hours": "Mon-Sun, 10:00 AM - 9:00 PM IST",
        "email_general": "service@samsonite.com",
        "email_orders": "ecomservice.in@samsonite.com",
        "email_corporate": "CorporateSales.India@samsonite.com",
    },
}
if os.path.exists(SITE_INFO_FILE):
    try:
        with open(SITE_INFO_FILE, "r", encoding="utf-8") as f:
            loaded_info = json.load(f)
            if isinstance(loaded_info, dict) and loaded_info:
                STORE_INFO = loaded_info
    except Exception:
        pass

CARTS: dict[str, list[dict]] = {}
SESSIONS: dict[str, object] = {}
LAST_RESULTS: dict[str, list[dict]] = {}
SESSION_STATE: dict[str, dict] = {}

ALLOWED_IMG_HOSTS = (
    "samsonite.in",
    "www.samsonite.in",
    "scene7.com",
    "amazonaws.com",
    "cloudfront.net",
    "demandware.static",
)

HARD_OFFTOPIC_RE = re.compile(
    r"^\s*(write\s+(a\s+)?(python|sql|js|html)\s+(code|script)|solve\s+this\s+equation|who\s+is\s+the\s+prime\s+minister|capital\s+of\s+\w+)\b",
    re.I,
)

TRANSPARENT_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00"
    b"\x00\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _state(session_id: str) -> dict:
    return SESSION_STATE.setdefault(
        session_id,
        {
            "last_skus": [],
            "preferred_color": "",
            "preferred_size": "",
            "max_price_inr": None,
            "last_policy_topic": "",
        },
    )


def _norm_cat(cat: Optional[str]) -> Optional[str]:
    if not cat:
        return None
    c = cat.strip().lower()
    if any(k in c for k in ("back", "laptop", "office bag", "work")):
        return "backpack"
    if any(k in c for k in ("duff", "bag", "tote", "crossbody", "weekender")):
        return "duffle"
    if any(k in c for k in ("acc", "tag", "sleeve", "pouch", "organizer", "pillow")):
        return "accessories"
    if any(k in c for k in ("lug", "spinner", "trunk", "cabin", "check-in", "checkin", "suitcase")):
        return "luggage"
    return c


def _parse_budget_from_query(text: str) -> Optional[int]:
    low = (text or "").lower()
    m_k = re.search(r"(?:under|below|within|max|upto|up\s*to)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)\s*k\b", low)
    if m_k:
        return int(float(m_k.group(1)) * 1000)
    m_num = re.search(r"(?:under|below|within|max|upto|up\s*to)\s*(?:rs\.?|inr|₹)?\s*([\d,]{3,7})\b", low)
    if m_num:
        return _clean_price(m_num.group(1))
    return None


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return (dot / (na * nb)) if na and nb else 0.0


def _query_embedding(text: str) -> list[float]:
    if not VECTOR_INDEX or not text.strip():
        return []
    try:
        res = client.models.embed_content(model=EMBED_MODEL, contents=text)
        emb = res.embeddings[0].values if res and res.embeddings else []
        return [float(x) for x in emb]
    except Exception:
        return []


def _filter_products_to_reply(reply: str, products: list[dict]) -> list[dict]:
    """SKU-first card matching (supports optional `ss-` prefix) so rendered cards match the reply."""
    if not reply:
        return []
    low_reply = reply.lower()
    matched = []
    seen_keys = set()

    sku_codes = re.findall(r"\b(?:ss-)?[a-z0-9]{2,8}[-_]\d{3,6}\b", reply, flags=re.I)
    by_sku = {}
    for p in products or []:
        for k in (p.get("sku"), p.get("sku_official")):
            if k:
                by_sku[_strip_ss(str(k))] = p

    for code in sku_codes:
        k = _strip_ss(code)
        p = by_sku.get(k)
        if not p:
            found = _find_product(code)
            if found:
                p = _serialize_product(found)
        if p:
            dedup = _strip_ss(str(p.get("sku_official") or p.get("sku") or p.get("name") or ""))
            if dedup and dedup not in seen_keys:
                seen_keys.add(dedup)
                matched.append(p)

    if matched:
        return matched[:6]

    stop_words = {
        "spinner", "exp", "with", "from", "samsonite", "hardside", "softside",
        "large", "medium", "small", "bag", "bags", "luggage", "set", "inch", "cm", "series"
    }
    for p in products or []:
        name = str(p.get("full_name") or p.get("name") or "").strip()
        name_low = name.lower()
        tokens = [
            tok for tok in re.split(r"[^a-z0-9]+", name_low)
            if len(tok) >= 3 and tok not in stop_words
        ]
        model_hits = [tok for tok in tokens if tok in low_reply and not tok.isdigit()]
        if (name_low and len(name_low) > 5 and name_low in low_reply) or len(model_hits) >= 1:
            dedup = _strip_ss(str(p.get("sku_official") or p.get("sku") or name_low))
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                matched.append(p)
    return matched[:6]


def _serialize_product(x: dict) -> dict:
    norm = _normalize_product_record(x)
    specs = norm.get("specs") if isinstance(norm.get("specs"), dict) else {}
    return {
        "sku": norm.get("sku") or "",
        "sku_official": norm.get("sku_official") or "",
        "brand_line": norm.get("brand_line") or "Samsonite",
        "collection": norm.get("collection") or norm.get("brand_line") or "Samsonite",
        "category": norm.get("category") or "",
        "name": norm.get("name") or "",
        "full_name": norm.get("full_name") or norm.get("name") or "",
        "color": norm.get("color") or "",
        "colors_available": norm.get("colors_available") or [],
        "material": norm.get("material") or "",
        "shell_type": norm.get("shell_type") or "",
        "sizes_available": norm.get("sizes_available") or [],
        "size_cm": norm.get("size_cm") or "",
        "volume": norm.get("volume") or "",
        "weight": norm.get("weight") or "",
        "warranty": norm.get("warranty") or "",
        "price_inr": norm.get("price_inr") or 0,
        "mrp_inr": norm.get("mrp_inr") or 0,
        "discount_pct": norm.get("discount_pct") or 0,
        "personalisation_available": bool(norm.get("personalisation_available", False)),
        "in_stock": bool(norm.get("in_stock", True)),
        "description": norm.get("description") or "",
        "specs": specs,
        "url": norm.get("url") or "",
        "image": norm.get("image") or "",
    }


def _find_product(sku_or_name: str) -> Optional[dict]:
    key = (sku_or_name or "").strip().lower()
    key_norm = _strip_ss(key)
    if not key:
        return None
    for p in CATALOG:
        if key_norm in {_strip_ss(str(p.get("sku", ""))), _strip_ss(str(p.get("sku_official", "")))}:
            return p
    for p in CATALOG:
        if key in str(p.get("full_name", "")).lower() or key in str(p.get("name", "")).lower():
            return p
    return None


def search_products(
    session_id: str,
    query: str = "",
    category: Optional[str] = None,
    color: Optional[str] = None,
    size_query: Optional[str] = None,
    shell_preference: Optional[str] = None,
    trip_type: Optional[str] = None,
    min_price_inr: Optional[int] = None,
    max_price_inr: Optional[int] = None,
    sort_by: str = "relevance",
    in_stock_only: bool = False,
    limit: int = 5,
) -> dict:
    """Search Samsonite India catalog with intent slots, budget, shell/trip hints, and session memory."""
    st = _state(session_id)
    q = (query or "").strip().lower()
    cat = _norm_cat(category)
    parsed_budget = _parse_budget_from_query(q)
    effective_max = (
        max_price_inr
        if max_price_inr is not None
        else (parsed_budget if parsed_budget is not None else st.get("max_price_inr"))
    )
    if max_price_inr is not None:
        st["max_price_inr"] = max_price_inr
    elif parsed_budget is not None:
        st["max_price_inr"] = parsed_budget

    col = (color or "").strip().lower()
    if color:
        st["preferred_color"] = color.strip()
    sz = (size_query or "").strip().lower()
    if size_query:
        st["preferred_size"] = size_query.strip()

    shell = (shell_preference or "").strip().lower()
    q_vec = _query_embedding(f"{q} {cat or ''} {shell} {trip_type or ''} {sz}".strip())

    scored = []
    q_tokens = [t for t in re.split(r"[^a-z0-9]+", q) if len(t) >= 3]

    for p in CATALOG:
        if in_stock_only and not bool(p.get("in_stock", True)):
            continue
        item_cat = str(p.get("category", "")).lower()
        price = _clean_price(p.get("price_inr"))
        clean_col = _clean_color(p.get("color"))
        sizes_raw = p.get("sizes_available")
        sizes = [str(s) for s in sizes_raw if s] if isinstance(sizes_raw, list) else []
        sizes_blob = " ".join(sizes).lower()

        hay = " ".join([
            str(p.get("brand_line", "")),
            str(p.get("collection", "")),
            str(p.get("name", "")),
            str(p.get("sku", "")),
            str(p.get("sku_official", "")),
            clean_col,
            str(p.get("material", "")),
            str(p.get("shell_type", "")),
            str(p.get("size_cm", "")),
            str(p.get("volume", "")),
            str(p.get("weight", "")),
            str(p.get("warranty", "")),
            str(p.get("description", "")),
            sizes_blob,
        ]).lower()

        if cat and cat not in item_cat:
            continue
        if min_price_inr is not None and price > 0 and price < min_price_inr:
            continue
        if effective_max is not None and price > 0 and price > effective_max:
            continue

        score = float(fuzz.WRatio(q, hay)) if q else 55.0
        for tok in q_tokens:
            if tok in hay:
                score += 8.0
        if q_vec:
            vec_key = str(p.get("sku") or p.get("url") or "")
            if vec_key in VECTOR_INDEX:
                score += _cosine(q_vec, VECTOR_INDEX[vec_key]) * 35.0
        if shell in ("hard", "hardside") or "hard" in q:
            if any(k in hay for k in ("hard", "polycarbonate", "curv", "roxkin", "hs ", "spinner")):
                score += 18.0
        if "8 wheel" in q or "eight wheel" in q:
            if "spinner" in hay:
                score += 16.0
        if col:
            score += 24.0 if col in clean_col.lower() else -10.0
        if sz:
            score += 24.0 if (sz in sizes_blob or sz in hay) else -10.0

        scored.append((score, price, int(p.get("discount_pct") or 0), p))

    if sort_by == "price_asc":
        scored.sort(key=lambda t: (t[1] if t[1] > 0 else 10**9, -t[0]))
    elif sort_by == "price_desc":
        scored.sort(key=lambda t: (-t[1], -t[0]))
    elif sort_by == "discount_desc":
        scored.sort(key=lambda t: (-t[2], -t[0]))
    else:
        scored.sort(key=lambda t: (-t[0], t[1] if t[1] > 0 else 10**9))

    shown = [item for _, _, _, item in scored[: max(1, min(limit, 6))]]
    LAST_RESULTS[session_id] = shown
    st["last_skus"] = [str(x.get("sku") or x.get("sku_official") or "") for x in shown if x]

    return {
        "total_found": len(scored),
        "products": [_serialize_product(x) for x in shown],
    }


def compare_products(session_id: str, skus_or_names: list[str]) -> dict:
    st = _state(session_id)
    targets = skus_or_names or st.get("last_skus", [])[:3]
    found = []
    for ref in targets[:4]:
        p = _find_product(ref)
        if p:
            found.append(_serialize_product(p))
    if not found and LAST_RESULTS.get(session_id):
        found = [_serialize_product(p) for p in LAST_RESULTS[session_id][:3]]
    LAST_RESULTS[session_id] = found
    return {"count": len(found), "comparison": found}


def _cart_summary(session_id: str) -> dict:
    cart = CARTS.setdefault(session_id, [])
    subtotal = sum(_clean_price(i.get("price_inr")) * int(i.get("qty") or 1) for i in cart)
    threshold = int((STORE_INFO.get("promo_terms") or {}).get("cart_threshold_inr") or 15000)
    remaining = max(0, threshold - subtotal) if subtotal > 0 else threshold
    return {
        "items": cart,
        "item_count": sum(int(i.get("qty") or 1) for i in cart),
        "bag_total_inr": subtotal,
        "promo_threshold_inr": threshold,
        "promo_note": (
            "Cart meets threshold check (verify exclusions on discounted items)."
            if subtotal >= threshold
            else f"Add Rs. {remaining:,} more in non-discounted items to check Rs. {threshold:,} cart-offer eligibility."
        ),
    }


def add_to_cart(session_id: str, sku: str, size: str = "", quantity: int = 1) -> dict:
    st = _state(session_id)
    qty = max(1, int(quantity or 1))
    prod = _find_product(sku)
    if not prod and st.get("last_skus"):
        prod = _find_product(st["last_skus"][0])
    if not prod:
        return {"status": "error", "message": f"Product {sku} not found in catalog."}
    eff_size = (size or st.get("preferred_size") or "").strip()
    cart = CARTS.setdefault(session_id, [])
    prod_sku = str(prod.get("sku") or prod.get("sku_official") or "")
    key = f"{prod_sku}::{eff_size}"
    existing = next((c for c in cart if c["key"] == key), None)
    if existing:
        existing["qty"] += qty
    else:
        cart.append({
            "key": key,
            "sku": prod_sku,
            "name": prod.get("full_name") or prod.get("name") or prod_sku,
            "size": eff_size,
            "price_inr": _clean_price(prod.get("price_inr")),
            "qty": qty,
            "url": prod.get("url") or "[https://www.samsonite.in/](https://www.samsonite.in/)",
        })
    return {"status": "added", "item": prod.get("full_name") or prod.get("name") or prod_sku, "size": eff_size, **_cart_summary(session_id)}


def update_cart_qty(session_id: str, sku: str, quantity: int, size: str = "") -> dict:
    cart = CARTS.setdefault(session_id, [])
    key_q = _strip_ss(sku)
    kept = []
    updated = False
    for item in cart:
        matches = (
            _strip_ss(str(item.get("sku", ""))) == key_q
            and (not size or str(item.get("size", "")).lower() == size.lower())
        )
        if matches:
            updated = True
            if int(quantity) > 0:
                item["qty"] = int(quantity)
                kept.append(item)
        else:
            kept.append(item)
    CARTS[session_id] = kept
    return {"status": "updated" if updated else "not_found", **_cart_summary(session_id)}


def remove_from_cart(session_id: str, sku: str, size: str = "") -> dict:
    return update_cart_qty(session_id, sku=sku, quantity=0, size=size)


def clear_cart(session_id: str) -> dict:
    CARTS[session_id] = []
    return {"status": "cleared", **_cart_summary(session_id)}


def get_store_info(session_id: str = "default", topic: str = "all") -> dict:
    st = _state(session_id)
    t = (topic or "all").strip().lower()
    if t in ("same", "that", "previous", "followup") and st.get("last_policy_topic"):
        t = st["last_policy_topic"]
    if t == "all":
        return STORE_INFO
    mapping = {
        "shipping": ("shipping",),
        "delivery": ("shipping",),
        "return": ("returns_and_exchanges", "refunds"),
        "returns": ("returns_and_exchanges", "refunds"),
        "refund": ("refunds", "returns_and_exchanges"),
        "exchange": ("returns_and_exchanges",),
        "warranty": ("warranty",),
        "fraud": ("fake_website_alert", "official_website"),
        "fake": ("fake_website_alert", "official_website"),
        "promo": ("promo_terms",),
        "offer": ("promo_terms",),
        "support": ("support", "official_website"),
        "contact": ("support", "official_website"),
        "personalisation": ("personalisation",),
    }
    keys = mapping.get(t)
    if not keys:
        return STORE_INFO
    st["last_policy_topic"] = t
    return {k: STORE_INFO[k] for k in keys if k in STORE_INFO}


def route_support_request(issue_type: str) -> dict:
    kind = (issue_type or "general").strip().lower()
    sup = STORE_INFO.get("support") or {}
    if any(k in kind for k in ("order", "track", "delivery", "shipping", "return", "refund")):
        return {
            "channel_email": sup.get("email_orders", "ecomservice.in@samsonite.com"),
            "phone": sup.get("phone", "+91 9370954059"),
            "hours": sup.get("hours", "Mon-Sun, 10:00 AM - 9:00 PM IST"),
            "checklist": ["Order ID", "SKU / product name", "Delivery PIN code", "Invoice copy"],
        }
    return {
        "channel_email": sup.get("email_general", "service@samsonite.com"),
        "phone": sup.get("phone", "+91 9370954059"),
        "hours": sup.get("hours", "Mon-Sun, 10:00 AM - 9:00 PM IST"),
        "checklist": ["Purchase invoice / guarantee card", "SKU & batch code", "Clear photos of damage"],
    }


def _sync_catalog_worker() -> None:
    """Fetch new product URLs from samsonite.in sitemap.xml and append any missing items to catalog."""
    global CATALOG
    SYNC_STATE["status"] = "running"
    SYNC_STATE["message"] = "Checking samsonite.in sitemap for new products..."
    try:
        req = urllib.request.Request(
            "[https://www.samsonite.in/sitemap.xml](https://www.samsonite.in/sitemap.xml)",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            xml_data = resp.read().decode("utf-8", errors="ignore")

        locs = re.findall(r"<loc>\s*(.*?)\s*</loc>", xml_data, flags=re.I)
        prod_urls = [
            u.strip() for u in locs
            if u.strip().lower().endswith(".html")
            and "samsonite.in" in u.lower()
            and not any(k in u.lower() for k in ("shipping", "returns", "warranty", "privacy", "sitemap", "contact"))
        ]

        added = 0
        with CATALOG_LOCK:
            existing_urls = {str(p.get("url") or "").lower() for p in CATALOG}
            for u in prod_urls[:200]:
                if u.lower() in existing_urls:
                    continue
                slug = u.rstrip("/").split("/")[-1].replace(".html", "")
                cat = "backpack" if "backpack" in u.lower() else (
                    "duffle" if "bag" in u.lower() or "duffle" in u.lower() else "luggage"
                )
                record = _normalize_product_record({
                    "sku": slug,
                    "sku_official": slug,
                    "brand_line": "Samsonite",
                    "category": cat,
                    "name": slug.replace("-", " ").title(),
                    "url": u,
                    "image": "",
                    "in_stock": True,
                })
                CATALOG.append(record)
                existing_urls.add(u.lower())
                added += 1

            if added > 0:
                _save_catalog(CATALOG)

        SYNC_STATE["status"] = "ok"
        SYNC_STATE["last_sync"] = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
        SYNC_STATE["added_count"] = added
        SYNC_STATE["total_items"] = len(CATALOG)
        SYNC_STATE["message"] = f"Synced {added} new items (total {len(CATALOG)})."
    except Exception as exc:
        SYNC_STATE["status"] = "idle"
        SYNC_STATE["message"] = f"Using saved catalog (live sync skipped: {exc})"


SYSTEM_INSTRUCTION = (
    "You are the official Samsonite India storefront assistant for [https://www.samsonite.in/](https://www.samsonite.in/). "
    "Use search_products for shopping queries, compare_products for comparisons, "
    "add_to_cart / update_cart_qty / remove_from_cart / clear_cart for bag actions, "
    "get_store_info for official policies/promos/fraud alerts, and route_support_request for escalations. "
    "CRITICAL: Only recommend products returned by search_products/compare_products. "
    "Always refer to products by their full_name (collection + variant) and exact SKU from the tool output. "
    "If price_inr is 0 or missing, say 'Price on request' instead of guessing a price. "
    "Write in clean plain text: do NOT use backticks around SKUs, markdown asterisks, raw image URLs, or raw product links; "
    "the UI renders product cards automatically. Keep recommendations concise (3-5 items). "
    "If the user sends a voice/audio message in ANY language worldwide (e.g., English, French, Spanish, Japanese, Arabic, Mandarin, German, Hindi, etc.), "
    "automatically detect the language, translate the shopping intent into English keywords when calling search_products or compare_products "
    "(since the catalog is in English), and reply naturally in the exact same language the user spoke. "
    "If the user uploads an image of luggage, a backpack, or a bag, identify its category, style, colour, and approximate size, "
    "call search_products using English keywords, and recommend matching Samsonite India items."
)


def get_chat(session_id: str):
    if session_id not in SESSIONS:
        SESSIONS[session_id] = client.chats.create(
            model=MODEL_NAME,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[
                    search_products,
                    compare_products,
                    add_to_cart,
                    update_cart_qty,
                    remove_from_cart,
                    clear_cart,
                    get_store_info,
                    route_support_request,
                ],
                temperature=0.2,
            ),
        )
    return SESSIONS[session_id]


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Samsonite India Storefront Assistant</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; font-family: "Helvetica Neue", Arial, sans-serif; background: #f2f2f2; color: #111; }
    .topbar { background: #fff; border-bottom: 1px solid #e5e5e5; padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; gap: 12px; flex-wrap: wrap; }
    .brand-logo { font-weight: 800; letter-spacing: 0.14em; font-size: 18px; }
    .nav-pills { display: flex; gap: 16px; font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; flex-wrap: wrap; }
    .nav-pills button { background: none; border: none; border-bottom: 2px solid transparent; padding: 6px 0; cursor: pointer; font-weight: 600; color: #111; }
    .nav-pills button:hover { border-bottom-color: #111; }
    .top-actions { display: flex; gap: 8px; align-items: center; }
    .sync-btn { background: #fff; color: #111; border: 1px solid #111; padding: 9px 14px; font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; cursor: pointer; }
    .sync-btn:hover { background: #f5f5f5; }
    .bag-btn { background: #111; color: #fff; border: none; padding: 9px 16px; font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; cursor: pointer; }
    .sync-bar { max-width: 1080px; margin: 10px auto 0; padding: 0 16px; font-size: 12px; color: #444; display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
    .container { max-width: 1080px; margin: 12px auto 24px; padding: 0 16px; display: flex; flex-direction: column; gap: 14px; }
    .chat-box { background: #fff; border: 1px solid #e5e5e5; min-height: 62vh; max-height: 70vh; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 14px; }
    .msg { max-width: 86%; padding: 12px 16px; font-size: 14px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
    .user { align-self: flex-end; background: #111; color: #fff; }
    .bot { align-self: flex-start; background: #fafafa; border: 1px solid #e5e5e5; }
    .chips-row { display: flex; flex-wrap: wrap; gap: 8px; align-self: flex-start; }
    .chip-btn { background: #fff; border: 1px solid #111; padding: 6px 12px; font-size: 12px; cursor: pointer; }
    .chip-btn:hover { background: #111; color: #fff; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(265px, 1fr)); gap: 14px; }
    .card { background: #fff; border: 1px solid #e5e5e5; padding: 16px; display: flex; flex-direction: column; gap: 6px; font-family: "Helvetica Neue", Arial, sans-serif; }
    .card img { width: 100%; height: 140px; object-fit: contain; background: #fff; margin-bottom: 6px; }
    .line { font-size: 12px; color: #222; font-weight: 500; }
    .title { font-size: 20px; font-weight: 800; color: #000; text-decoration: none; text-transform: uppercase; letter-spacing: 0.02em; line-height: 1.15; }
    .subtitle { font-size: 12px; font-weight: 700; color: #111; text-transform: uppercase; letter-spacing: 0.04em; margin-bottom: 6px; }
    .stock { font-size: 12px; color: #059669; font-weight: 600; display: flex; align-items: center; gap: 6px; }
    .stock::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: #059669; display: inline-block; }
    .mrp-label { font-size: 11px; color: #333; margin-top: 2px; }
    .price { font-size: 20px; font-weight: 800; color: #000; }
    .tax-note { font-size: 11px; color: #555; font-style: italic; }
    .card-hr { border: none; border-top: 1px solid #e0e0e0; margin: 8px 0; }
    .attr-label { font-size: 12px; color: #222; margin-bottom: 4px; }
    .attr-label strong { text-transform: uppercase; }
    .swatches { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px; }
    .swatch { width: 24px; height: 24px; border-radius: 50%; border: 1px solid #ccc; cursor: pointer; padding: 2px; background-clip: content-box; }
    .swatch.active { border: 2px solid #000; }
    .sizes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin-bottom: 8px; }
    .size-chip { border: 1px solid #d4d4d4; background: #fff; padding: 6px 4px; font-size: 11px; cursor: pointer; text-align: center; line-height: 1.3; }
    .size-chip strong { display: block; font-size: 11px; color: #111; }
    .size-chip.active { border: 2px solid #000; background: #fff; color: #000; }
    .pers-badge { display: inline-flex; align-items: center; gap: 8px; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.03em; color: #111; text-decoration: underline; margin-top: 4px; }
    .pers-abc { border: 1.5px solid #000; padding: 2px 5px; font-size: 10px; font-weight: 800; text-decoration: none; display: inline-block; }
    .specs { font-size: 12px; color: #333; line-height: 1.45; border-top: 1px solid #efefef; padding-top: 8px; }
    .card-actions { display: flex; gap: 8px; margin-top: auto; }
    .add-btn { flex: 1; background: #111; color: #fff; border: none; padding: 10px; font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; cursor: pointer; }
    .cmp-btn { background: #fff; color: #111; border: 1px solid #111; padding: 10px; font-size: 11px; font-weight: 700; text-transform: uppercase; cursor: pointer; }
    .composer { display: flex; gap: 10px; align-items: center; background: #fff; border: 1px solid #e5e5e5; padding: 12px; }
    .composer input[type="text"] { flex: 1; border: 1px solid #ccc; padding: 12px; font-size: 14px; }
    .composer button[type="submit"] { background: #111; color: #fff; border: none; padding: 12px 24px; font-weight: 700; text-transform: uppercase; cursor: pointer; }
    .composer button:disabled { opacity: 0.6; cursor: not-allowed; }
    .icon-btn { width: 42px; height: 42px; border-radius: 50%; border: 1px solid #d4d4d4; background: #fff; color: #111; display: inline-flex; align-items: center; justify-content: center; cursor: pointer; flex-shrink: 0; padding: 0; }
    .icon-btn:hover { background: #f3f3f3; }
    .mic-btn { background: #22c55e; border-color: #22c55e; color: #111; }
    .mic-btn:hover { background: #16a34a; border-color: #16a34a; }
    .mic-btn.recording { background: #dc2626; border-color: #dc2626; color: #fff; animation: pulse 1s infinite; }
    @keyframes pulse { 0%, 100% { transform: scale(1); } 50% { transform: scale(1.08); } }
    .attach-preview { display: none; align-items: center; gap: 10px; background: #fff; border: 1px solid #e5e5e5; border-bottom: none; padding: 8px 12px; font-size: 12px; }
    .attach-preview.show { display: flex; }
    .attach-preview img { width: 44px; height: 44px; object-fit: cover; border: 1px solid #ddd; }
    .modal-backdrop { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.45); z-index: 30; align-items: center; justify-content: center; }
    .modal-backdrop.open { display: flex; }
    .modal { background: #fff; width: min(460px, 92vw); max-height: 80vh; overflow-y: auto; padding: 20px; border: 1px solid #ddd; display: flex; flex-direction: column; gap: 12px; }
    .modal h3 { margin: 0; font-size: 16px; letter-spacing: 0.06em; text-transform: uppercase; }
    .cart-item { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 13px; border-bottom: 1px solid #eee; padding: 8px 0; }
    .mini-btn { border: 1px solid #111; background: #fff; padding: 3px 8px; font-size: 11px; cursor: pointer; }
    .modal-actions { display: flex; justify-content: flex-end; gap: 8px; }
    .modal-actions button { padding: 8px 14px; border: 1px solid #111; background: #fff; cursor: pointer; font-size: 12px; text-transform: uppercase; }
    .modal-actions button.primary { background: #111; color: #fff; }
  </style>
</head>
<body>
  <div class="topbar">
    <div class="brand-logo">SAMSONITE</div>
    <div class="nav-pills">
      <button type="button" onclick="quickAsk('Show new arrivals')">New Arrivals</button>
      <button type="button" onclick="quickAsk('Show hardside spinner luggage')">Luggage</button>
      <button type="button" onclick="quickAsk('Show work backpacks')">Backpacks</button>
      <button type="button" onclick="quickAsk('Show bags and duffles')">Bags</button>
      <button type="button" onclick="quickAsk('Show travel accessories')">Accessories</button>
      <button type="button" onclick="quickAsk('Return policy, warranty, and official site alert')">Policies</button>
    </div>
    <div class="top-actions">
      <button type="button" class="sync-btn" id="syncBtn" onclick="syncCatalog()">Sync Catalog</button>
      <button type="button" class="bag-btn" id="bagBtn" onclick="openBag()">Bag (0)</button>
    </div>
  </div>

  <div class="sync-bar">
    <span id="syncStatus">Catalog ready</span>
    <span>Official site: [https://www.samsonite.in/](https://www.samsonite.in/)</span>
  </div>

  <div class="container">
    <div class="chat-box" id="chatBox">
      <div class="msg bot">Welcome to Samsonite India. Type, upload a luggage photo, or tap the green mic to speak in any language.</div>
      <div class="chips-row">
        <button type="button" class="chip-btn" onclick="quickAsk('Show hard side luggage with 8 wheels')">8-wheel hardside luggage</button>
        <button type="button" class="chip-btn" onclick="quickAsk('Recommend cabin luggage under Rs. 18000')">Cabin under Rs. 18k</button>
        <button type="button" class="chip-btn" onclick="quickAsk('Compare the top 2 spinners')">Compare top 2</button>
        <button type="button" class="chip-btn" onclick="quickAsk('Return, refund, and warranty policy')">Return & warranty</button>
      </div>
    </div>
    <div>
      <div class="attach-preview" id="attachPreview">
        <img id="previewImg" src="" alt="Preview" />
        <span id="previewName">Image attached</span>
        <button type="button" class="mini-btn" onclick="clearAttachment()">Remove</button>
      </div>
      <form class="composer" id="form" action="javascript:void(0);" onsubmit="return false;">
        <input id="imgInput" type="file" accept="image/*" style="display:none" />
        <button type="button" class="icon-btn" id="camBtn" title="Upload or take luggage photo" onclick="document.getElementById('imgInput').click()">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/>
            <circle cx="12" cy="13" r="4"/>
          </svg>
        </button>
        <input id="input" type="text" autocomplete="off" placeholder="Type, upload a luggage photo, or tap the mic to speak in any language..." />
        <button type="button" class="icon-btn mic-btn" id="micBtn" title="Tap to speak in any language" onclick="toggleVoice()">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor">
            <path d="M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2z"/>
          </svg>
        </button>
        <button id="sendBtn" type="submit">Send</button>
      </form>
    </div>
  </div>

  <div class="modal-backdrop" id="bagModal" onclick="if(event.target===this) closeBag()">
    <div class="modal">
      <h3>Your Bag</h3>
      <div id="bagItems">Your bag is empty.</div>
      <div id="bagTotal" style="font-weight:700; font-size:14px;"></div>
      <div id="bagPromo" style="font-size:12px; color:#444;"></div>
      <div class="modal-actions">
        <button type="button" onclick="send('Clear my bag'); closeBag();">Clear</button>
        <button type="button" onclick="closeBag()">Close</button>
        <button type="button" class="primary" id="checkoutBtn" onclick="proceedToCheckout()">Proceed to Payment</button>
      </div>
    </div>
  </div>

  <script>
    const sid = "s_" + Math.random().toString(36).slice(2, 9);
    const chatBox = document.getElementById("chatBox");
    const form = document.getElementById("form");
    const inputEl = document.getElementById("input");
    const sendBtn = document.getElementById("sendBtn");
    const syncBtn = document.getElementById("syncBtn");
    const syncStatusEl = document.getElementById("syncStatus");
    const imgInput = document.getElementById("imgInput");
    const attachPreview = document.getElementById("attachPreview");
    const previewImg = document.getElementById("previewImg");
    const previewName = document.getElementById("previewName");
    const micBtn = document.getElementById("micBtn");

    const selectedSizes = {};
    let currentCart = [];
    let promoNote = "";
    let isSending = false;
    let pendingImgB64 = null;
    let pendingImgMime = null;
    let mediaRecorder = null;
    let audioChunks = [];

    function escHtml(s) {
      return String(s || "").replace(/[&<>"']/g, function(m) {
        return { "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[m];
      });
    }

    function cleanDisplayText(text) {
      return String(text || "")
        .split("```").join("")
        .split("`").join("")
        .split("**").join("")
        .replace(/^\s*\*\s+/gm, "- ")
        .replace(/https?:\/\/\S+/g, "")
        .replace(/\(\s*\)/g, "")
        .trim();
    }

    imgInput.addEventListener("change", function() {
      const file = imgInput.files && imgInput.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = function() {
        const dataUrl = String(reader.result || "");
        const parts = dataUrl.split(",");
        pendingImgMime = file.type || "image/jpeg";
        pendingImgB64 = parts[1] || null;
        previewImg.src = dataUrl;
        previewName.textContent = file.name || "Luggage photo";
        attachPreview.classList.add("show");
      };
      reader.readAsDataURL(file);
    });

    function clearAttachment() {
      pendingImgB64 = null;
      pendingImgMime = null;
      imgInput.value = "";
      attachPreview.classList.remove("show");
    }

    async function toggleVoice() {
      if (mediaRecorder && mediaRecorder.state === "recording") {
        mediaRecorder.stop();
        micBtn.classList.remove("recording");
        return;
      }
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const mime = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "audio/mp4";
        mediaRecorder = new MediaRecorder(stream, { mimeType: mime });
        audioChunks = [];
        mediaRecorder.ondataavailable = function(e) { if (e.data.size > 0) audioChunks.push(e.data); };
        mediaRecorder.onstop = function() {
          stream.getTracks().forEach(function(t) { t.stop(); });
          const blob = new Blob(audioChunks, { type: mime });
          const reader = new FileReader();
          reader.onloadend = function() {
            const b64 = String(reader.result || "").split(",")[1] || null;
            if (b64) send(inputEl.value.trim(), { audio_b64: b64, audio_mime: mime });
            inputEl.value = "";
          };
          reader.readAsDataURL(blob);
        };
        mediaRecorder.start();
        micBtn.classList.add("recording");
      } catch (err) {
        addMsg("Microphone access denied or unavailable: " + err.message, "bot");
      }
    }

    async function refreshCatalogStatus() {
      try {
        const res = await fetch("/catalog-status");
        if (!res.ok) return;
        const st = await res.json();
        const ts = st.last_sync ? (" | Last sync: " + st.last_sync) : "";
        syncStatusEl.textContent = "Catalog items: " + (st.total_items || 0) + " (" + (st.status || "ready") + ")" + ts;
      } catch (e) {}
    }

    async function syncCatalog() {
      syncBtn.disabled = true;
      syncStatusEl.textContent = "Syncing new products from samsonite.in...";
      try {
        const res = await fetch("/sync-catalog", { method: "POST" });
        const data = await res.json();
        syncStatusEl.textContent = data.message || "Sync complete.";
        setTimeout(refreshCatalogStatus, 2500);
      } catch (e) {
        syncStatusEl.textContent = "Sync request failed.";
      } finally {
        syncBtn.disabled = false;
      }
    }

    function openBag() {
      const box = document.getElementById("bagItems");
      const tot = document.getElementById("bagTotal");
      const promo = document.getElementById("bagPromo");
      if (!currentCart.length) {
        box.textContent = "Your bag is empty.";
        tot.textContent = "";
        promo.textContent = "";
      } else {
        box.innerHTML = "";
        currentCart.forEach(function(i) {
          const qty = Number(i.qty) || 1;
          const lineTotal = (Number(i.price_inr) || 0) * qty;
          const row = document.createElement("div");
          row.className = "cart-item";

          const info = document.createElement("div");
          const strong = document.createElement("strong");
          strong.textContent = i.name || i.sku || "Item";
          info.appendChild(strong);
          if (i.size) info.appendChild(document.createTextNode(" (" + i.size + ")"));
          info.appendChild(document.createTextNode(" x " + qty));

          const right = document.createElement("div");
          right.style.display = "flex";
          right.style.alignItems = "center";
          right.style.gap = "6px";

          const priceSpan = document.createElement("span");
          priceSpan.textContent = "Rs. " + lineTotal.toLocaleString("en-IN");

          const buyLink = document.createElement("a");
          buyLink.href = (i.url && String(i.url).startsWith("http")) ? i.url : "https://www.samsonite.in/";
          buyLink.target = "_blank";
          buyLink.rel = "noopener";
          buyLink.className = "mini-btn";
          buyLink.style.textDecoration = "none";
          buyLink.style.color = "#111";
          buyLink.textContent = "Buy";

          const remBtn = document.createElement("button");
          remBtn.type = "button";
          remBtn.className = "mini-btn";
          remBtn.textContent = "Remove";
          remBtn.addEventListener("click", function() {
            send("Remove " + (i.sku || "") + " from cart");
            closeBag();
          });

          right.appendChild(priceSpan);
          right.appendChild(buyLink);
          right.appendChild(remBtn);
          row.appendChild(info);
          row.appendChild(right);
          box.appendChild(row);
        });
        const sum = currentCart.reduce(function(acc, i) {
          return acc + (Number(i.price_inr) || 0) * (Number(i.qty) || 1);
        }, 0);
        tot.textContent = "Subtotal: Rs. " + sum.toLocaleString("en-IN");
        promo.textContent = promoNote;
      }
      document.getElementById("bagModal").classList.add("open");
    }

    function closeBag() {
      document.getElementById("bagModal").classList.remove("open");
    }

    function proceedToCheckout() {
      if (!currentCart.length) {
        window.open("https://www.samsonite.in/", "_blank", "noopener");
        return;
      }
      currentCart.forEach(function(item) {
        const target = (item.url && String(item.url).startsWith("http"))
          ? item.url
          : "https://www.samsonite.in/";
        window.open(target, "_blank", "noopener");
      });
    }

    function addMsg(text, role) {
      const div = document.createElement("div");
      div.className = "msg " + role;
      div.textContent = cleanDisplayText(text);
      chatBox.appendChild(div);
      chatBox.scrollTop = chatBox.scrollHeight;
      return div;
    }

    function colorToHex(name) {
      const n = String(name || "").toLowerCase();
      if (n.includes("brown") || n.includes("espresso") || n.includes("walnut")) return "#2b1d17";
      if (n.includes("black") || n.includes("noir") || n.includes("graphite")) return "#18181b";
      if (n.includes("navy") || n.includes("blue")) return "#1e3a5f";
      if (n.includes("grey") || n.includes("gray") || n.includes("silver") || n.includes("titanium")) return "#6b7280";
      if (n.includes("green") || n.includes("olive") || n.includes("khaki")) return "#3f4f3c";
      if (n.includes("red") || n.includes("maroon") || n.includes("burgundy")) return "#7f1d1d";
      if (n.includes("ivory") || n.includes("white") || n.includes("cream") || n.includes("beige")) return "#e7e5e4";
      return "#374151";
    }

    function formatSizeLabel(s) {
      const txt = String(s || "").trim();
      const low = txt.toLowerCase();
      if (low.includes("55")) return { label: "Small", cm: "55 cm" };
      if (low.includes("68")) return { label: "Medium", cm: "68 cm" };
      if (low.includes("79")) return { label: "Large", cm: "79 cm" };
      return { label: txt, cm: "" };
    }

    function renderCards(products) {
      if (!Array.isArray(products) || !products.length) return;
      const grid = document.createElement("div");
      grid.className = "grid";

      products.forEach(function(p, idx) {
        const rawSku = String(p.sku || p.sku_official || ("item_" + idx));
        const skuCode = String(p.sku_official || p.sku || "");
        const catBlob = (String(p.category || "") + " " + String(p.name || "") + " " + String(p.collection || "")).toLowerCase();
        const isNonLuggage = /backpack|accessor|sling|pouch|pillow|sleeve|tag|cover|wallet|toiletry|briefcase|tote|clutch|crossover/.test(catBlob);
        const sizes = isNonLuggage
          ? []
          : (Array.isArray(p.sizes_available) && p.sizes_available.length
              ? p.sizes_available
              : ["55 cm", "68 cm", "79 cm"]);
        const colors = Array.isArray(p.colors_available) && p.colors_available.length
          ? p.colors_available
          : (p.color ? [p.color] : []);
        const activeColor = colors[0] || "";
        const rawPrice = Number(p.price_inr || 0);
        const priceFormatted = rawPrice > 0
          ? "₹" + rawPrice.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
          : "Price on request";
        const collectionTitle = String(p.collection || p.brand_line || "Samsonite").toUpperCase();
        const variantSubtitle = String(p.name || "").toUpperCase();
        const hasImg = Boolean(p.image && String(p.image).startsWith("http"));
        const imgUrl = hasImg ? ("/img?url=" + encodeURIComponent(p.image)) : "";
        const safeUrl = (p.url && String(p.url).startsWith("http")) ? escHtml(p.url) : "#";

        const card = document.createElement("div");
        card.className = "card";
        card.innerHTML =
          (hasImg
            ? '<a href="' + safeUrl + '" target="_blank" rel="noopener"><img class="p-img" src="' + imgUrl + '" alt="' + escHtml(p.full_name || p.name) + '"/></a>'
            : '') +
          '<div class="line">' + escHtml(p.brand_line || "Samsonite") + '</div>' +
          '<a class="title" href="' + safeUrl + '" target="_blank" rel="noopener">' + escHtml(collectionTitle) + '</a>' +
          (variantSubtitle ? '<div class="subtitle">' + escHtml(variantSubtitle) + '</div>' : '') +
          '<div class="stock">' + (p.in_stock !== false ? "In Stock" : "Out of Stock") + '</div>' +
          (rawPrice > 0 ? '<div class="mrp-label">MRP (Maximum Retail Price)</div>' : '') +
          '<div class="price">' + priceFormatted + '</div>' +
          (rawPrice > 0 ? '<div class="tax-note">Incl of all taxes</div>' : '') +
          '<hr class="card-hr" />' +
          (activeColor
            ? '<div class="attr-label">Colour: <strong class="col-val">' + escHtml(activeColor) + '</strong></div><div class="swatches"></div>'
            : '') +
          (sizes.length ? '<div class="attr-label">Size:</div><div class="sizes"></div>' : '') +
          (p.personalisation_available
            ? '<a class="pers-badge" href="' + safeUrl + '" target="_blank" rel="noopener"><span class="pers-abc">ABC</span> PERSONALISE THIS PRODUCT</a>'
            : '') +
          '<div class="specs">' +
            (skuCode ? '<strong>SKU:</strong> ' + escHtml(skuCode) : '') +
            (p.warranty ? ' · <strong>Warranty:</strong> ' + escHtml(p.warranty) : '') +
          '</div>' +
          '<div class="card-actions">' +
            '<button type="button" class="add-btn">Add to Cart</button>' +
            '<button type="button" class="cmp-btn">Compare</button>' +
          '</div>';

        const imgEl = card.querySelector("img.p-img");
        if (imgEl) {
          imgEl.addEventListener("error", function() {
            if (imgEl.parentNode && imgEl.parentNode.parentNode) {
              imgEl.parentNode.parentNode.removeChild(imgEl.parentNode);
            }
          });
        }

        const swBox = card.querySelector(".swatches");
        const colVal = card.querySelector(".col-val");
        if (swBox && colVal) {
          colors.slice(0, 6).forEach(function(c, i) {
            const sw = document.createElement("button");
            sw.type = "button";
            sw.className = "swatch" + (i === 0 ? " active" : "");
            sw.title = c;
            sw.style.backgroundColor = colorToHex(c);
            sw.onclick = function() {
              swBox.querySelectorAll(".swatch").forEach(function(x) { x.classList.remove("active"); });
              sw.classList.add("active");
              colVal.textContent = c;
            };
            swBox.appendChild(sw);
          });
        }

        const szBox = card.querySelector(".sizes");
        if (szBox && sizes.length) {
          sizes.slice(0, 3).forEach(function(s, i) {
            const fmt = formatSizeLabel(s);
            const b = document.createElement("button");
            b.type = "button";
            b.className = "size-chip" + (i === 0 ? " active" : "");
            b.innerHTML = '<strong>' + escHtml(fmt.label) + '</strong>' + (fmt.cm ? escHtml(fmt.cm) : '');
            if (i === 0) selectedSizes[rawSku] = fmt.cm || fmt.label;
            b.onclick = function() {
              szBox.querySelectorAll(".size-chip").forEach(function(x) { x.classList.remove("active"); });
              b.classList.add("active");
              selectedSizes[rawSku] = fmt.cm || fmt.label;
            };
            szBox.appendChild(b);
          });
        }

        card.querySelector(".add-btn").onclick = function() {
          const sz = selectedSizes[rawSku] || "";
          send("Add " + (p.full_name || p.name || rawSku) + " (" + rawSku + ")" + (sz ? " size " + sz : "") + " to cart");
        };
        card.querySelector(".cmp-btn").onclick = function() {
          send("Compare " + (p.full_name || p.name || rawSku) + " details and warranty");
        };

        grid.appendChild(card);
      });

      chatBox.appendChild(grid);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    async function send(text, media) {
      const cleanText = String(text || "").trim();
      const opts = media || {};
      const imgB64 = pendingImgB64;
      const imgMime = pendingImgMime;
      if ((!cleanText && !imgB64 && !opts.audio_b64) || isSending) return;
      isSending = true;
      sendBtn.disabled = true;

      const userLabel = cleanText || (opts.audio_b64 ? "Voice message" : "Luggage photo");
      addMsg(userLabel + (cleanText && imgB64 ? " [Image attached]" : ""), "user");
      clearAttachment();
      const pendingBubble = addMsg("Searching Samsonite India...", "bot");

      try {
        const res = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            session_id: sid,
            message: cleanText,
            image_b64: imgB64,
            image_mime: imgMime,
            audio_b64: opts.audio_b64 || null,
            audio_mime: opts.audio_mime || null
          })
        });
        const rawBody = await res.text();
        let data = {};
        try {
          data = JSON.parse(rawBody);
        } catch (parseErr) {
          data = { detail: rawBody || "Invalid JSON response from server." };
        }

        if (!res.ok) {
          pendingBubble.textContent = "Error (" + res.status + "): " + (data.detail || res.statusText || "Request failed");
          return;
        }

        pendingBubble.textContent = cleanDisplayText(data.reply || "No response received.");
        renderCards(data.products || []);
        currentCart = Array.isArray(data.cart) ? data.cart : [];
        promoNote = data.promo_note || "";
        const totalQty = currentCart.reduce(function(acc, item) { return acc + (Number(item.qty) || 1); }, 0);
        document.getElementById("bagBtn").textContent = "Bag (" + totalQty + ")";
      } catch (err) {
        pendingBubble.textContent = "Network error: " + (err && err.message ? err.message : String(err));
      } finally {
        isSending = false;
        sendBtn.disabled = false;
        inputEl.focus();
      }
    }

    function quickAsk(q) { send(q); }

    function submitComposer(e) {
      if (e && typeof e.preventDefault === "function") e.preventDefault();
      const val = (inputEl.value || "").trim();
      if (!val && !pendingImgB64) return false;
      inputEl.value = "";
      send(val);
      return false;
    }

    form.addEventListener("submit", submitComposer);
    sendBtn.addEventListener("click", submitComposer);
    inputEl.addEventListener("keydown", function(e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        submitComposer(e);
      }
    });

    refreshCatalogStatus();
  </script>
</body>
</html>
"""


class ChatRequest(BaseModel):
    session_id: str
    message: str = ""
    image_b64: Optional[str] = None
    image_mime: Optional[str] = None
    audio_b64: Optional[str] = None
    audio_mime: Optional[str] = None


@app.get("/", response_class=HTMLResponse)
async def home():
    return HTML_PAGE


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "model": MODEL_NAME,
        "catalog_items": len(CATALOG),
        "vector_items": len(VECTOR_INDEX),
        "sync": SYNC_STATE,
    }


@app.get("/catalog-status")
async def catalog_status():
    return SYNC_STATE


@app.post("/sync-catalog")
async def sync_catalog():
    if SYNC_STATE.get("status") == "running":
        return {"status": "running", "message": "Catalog sync is already in progress."}
    t = threading.Thread(target=_sync_catalog_worker, daemon=True)
    t.start()
    return {"status": "started", "message": "Sync started in background. Checking samsonite.in sitemap..."}


@app.get("/img")
async def proxy_image(url: str):
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not any(
        parsed.netloc.lower().endswith(h) for h in ALLOWED_IMG_HOSTS
    ):
        return Response(content=TRANSPARENT_PNG, media_type="image/png")
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://www.samsonite.in/",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            content_type = resp.headers.get("Content-Type", "image/jpeg")
            if "image" not in content_type.lower():
                return Response(content=TRANSPARENT_PNG, media_type="image/png")
            return Response(content=resp.read(), media_type=content_type)
    except Exception:
        return Response(content=TRANSPARENT_PNG, media_type="image/png")


@app.post("/chat")
async def chat_endpoint(req: ChatRequest):
    try:
        msg = (req.message or "").strip()
        if msg and HARD_OFFTOPIC_RE.search(msg):
            summary = _cart_summary(req.session_id)
            return {
                "reply": "I can only assist with Samsonite India luggage, bags, comparisons, cart updates, and official store policies.",
                "products": [],
                "cart": summary["items"],
                "promo_note": summary["promo_note"],
            }

        LAST_RESULTS[req.session_id] = []
        chat = get_chat(req.session_id)

        parts = []
        prompt_text = f"[session_id={req.session_id}] "
        if msg:
            prompt_text += msg
        elif req.image_b64 and not req.audio_b64:
            prompt_text += "Find similar Samsonite India products matching this image."
        elif req.audio_b64:
            prompt_text += "Listen to the customer's voice message, detect their language, and help them in that same language."
        parts.append(prompt_text)

        if req.image_b64:
            img_bytes = base64.b64decode(req.image_b64)
            parts.append(types.Part.from_bytes(data=img_bytes, mime_type=req.image_mime or "image/jpeg"))

        if req.audio_b64:
            aud_bytes = base64.b64decode(req.audio_b64)
            parts.append(types.Part.from_bytes(data=aud_bytes, mime_type=req.audio_mime or "audio/webm"))

        payload = parts if len(parts) > 1 else parts[0]

        resp = None
        last_err = None
        for attempt in range(4):
            try:
                resp = chat.send_message(payload)
                break
            except Exception as exc:
                last_err = exc
                err_txt = str(exc)
                if any(tok in err_txt for tok in ("429", "500", "502", "503", "504", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                    time.sleep(2 * (attempt + 1))
                    continue
                raise

        if resp is None:
            if CATALOG and msg:
                search_products(req.session_id, query=msg, limit=4)
                products = [_serialize_product(x) for x in LAST_RESULTS.get(req.session_id, [])]
                summary = _cart_summary(req.session_id)
                if products:
                    names = ", ".join(p.get("full_name", p.get("name", "Item")) for p in products[:3])
                    return {
                        "reply": f"Our AI assistant is temporarily busy, but here are matching Samsonite India options: {names}.",
                        "products": products,
                        "cart": summary["items"],
                        "promo_note": summary["promo_note"],
                    }
            raise last_err

        reply = _clean_reply_text(resp.text)
        raw_products = [_serialize_product(x) for x in LAST_RESULTS.get(req.session_id, [])]
        filtered_products = _filter_products_to_reply(reply, raw_products)
        summary = _cart_summary(req.session_id)
        return {
            "reply": reply,
            "products": filtered_products,
            "cart": summary["items"],
            "promo_note": summary["promo_note"],
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))