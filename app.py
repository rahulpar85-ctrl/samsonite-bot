import json
import math
import os
import re
import time
import traceback
import urllib.request
from typing import Optional
from urllib.parse import urlparse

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


def _load_catalog() -> list[dict]:
    """Load product catalog list from products_catalog.json (preferred) or catalog.json."""
    for path in (os.environ.get("CATALOG_FILE", "products_catalog.json"), "catalog.json"):
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return [x for x in data if isinstance(x, dict)]
            except Exception:
                continue
    return []


def _load_vectors() -> dict[str, list[float]]:
    """Optional precomputed embeddings for lightweight cosine scoring."""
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

SITE_INFO_FILE = os.environ.get("SITE_INFO_FILE", "site_info.json")
STORE_INFO: dict = {
    "official_website": "https://www.samsonite.in/",
    "fake_website_alert": "ALERT: www.samsonite.in is the only official Samsonite website in India.",
    "shipping": "Free shipping on eligible orders (*T&C apply). Standard delivery is typically within 5 working days after confirmation.",
    "returns_and_exchanges": "7-day domestic return policy for unused/damaged items in original packaging with tags, invoice, and guarantee card. Direct exchanges are not supported for online orders; place a new order after return approval.",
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


def _clean_color(val: Optional[str]) -> str:
    s = (val or "").strip()
    if len(s) <= 1 or s.upper() in {"S", "M", "L", "XL", "XS", "NA", "N/A"}:
        return ""
    return s


def _clean_price(val) -> int:
    try:
        n = int(float(str(val or 0).replace(",", "").strip()))
        return n if n > 0 else 0
    except Exception:
        return 0


def _norm_cat(cat: Optional[str]) -> Optional[str]:
    if not cat:
        return None
    c = cat.strip().lower()
    if any(k in c for k in ("back", "laptop", "office bag", "work")):
        return "backpack"
    if any(k in c for k in ("duff", "bag", "tote", "crossbody", "weekender")):
        return "duffle"
    if any(k in c for k in ("acc", "tag", "sleeve", "pouch", "organizer")):
        return "accessories"
    if any(k in c for k in ("lug", "spinner", "trunk", "cabin", "check-in", "checkin", "suitcase")):
        return "luggage"
    return c


def _parse_budget_from_query(text: str) -> Optional[int]:
    """Extract Indian budget hints like 'under 18k', 'below Rs 15,000', 'max 20000'."""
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
    """Keep only product cards referenced in the assistant's reply when possible."""
    if not products or not reply:
        return products
    low_reply = reply.lower()
    matched = []
    seen_keys = set()
    stop_words = {
        "spinner", "exp", "with", "from", "samsonite", "hardside", "softside",
        "large", "medium", "small", "bag", "bags", "luggage", "set", "inch", "cm"
    }
    for p in products:
        name = str(p.get("name") or "").strip()
        sku = str(p.get("sku") or "").strip().lower()
        sku_off = str(p.get("sku_official") or "").strip().lower()
        name_low = name.lower()
        tokens = [
            tok for tok in re.split(r"[^a-z0-9]+", name_low)
            if len(tok) >= 3 and tok not in stop_words
        ]
        hit = (
            (sku and sku in low_reply)
            or (sku_off and sku_off in low_reply)
            or (name_low and name_low in low_reply)
            or any(tok in low_reply for tok in tokens[:2])
        )
        if hit:
            dedup = sku_off or sku or name_low
            if dedup not in seen_keys:
                seen_keys.add(dedup)
                matched.append(p)
    return matched if matched else products


def _serialize_product(x: dict) -> dict:
    return {
        "sku": x.get("sku") or "",
        "sku_official": x.get("sku_official") or "",
        "brand_line": x.get("brand_line") or "Samsonite",
        "name": x.get("name") or "",
        "color": _clean_color(x.get("color")),
        "material": x.get("material") or "",
        "shell_type": x.get("shell_type") or "",
        "sizes_available": x.get("sizes_available") if isinstance(x.get("sizes_available"), list) else [],
        "size_cm": x.get("size_cm") or "",
        "volume": x.get("volume") or "",
        "weight": x.get("weight") or "",
        "warranty": x.get("warranty") or "",
        "price_inr": _clean_price(x.get("price_inr")),
        "mrp_inr": _clean_price(x.get("mrp_inr")),
        "discount_pct": x.get("discount_pct") or 0,
        "personalisation_available": bool(x.get("personalisation_available", False)),
        "in_stock": bool(x.get("in_stock", True)),
        "url": x.get("url") or "",
        "image": x.get("image") or "",
    }


def _find_product(sku_or_name: str) -> Optional[dict]:
    key = (sku_or_name or "").strip().lower()
    if not key:
        return None
    for p in CATALOG:
        if key in {str(p.get("sku", "")).lower(), str(p.get("sku_official", "")).lower()}:
            return p
    for p in CATALOG:
        if key in str(p.get("name", "")).lower():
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
    limit: int = 8,
) -> dict:
    """Hybrid search across Samsonite India catalog with intent slots, budget, shell/trip hints, and session memory."""
    st = _state(session_id)
    q = (query or "").strip().lower()
    cat = _norm_cat(category)
    parsed_budget = _parse_budget_from_query(q)
    effective_max = max_price_inr if max_price_inr is not None else (parsed_budget if parsed_budget is not None else st.get("max_price_inr"))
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
    trip = (trip_type or "").strip().lower()
    q_vec = _query_embedding(f"{q} {cat or ''} {shell} {trip} {sz}".strip())

    trip_hints = {
        "cabin": ("55", "20", "cabin", "carry-on", "backpack"),
        "check-in": ("67", "68", "69", "75", "76", "79", "medium", "large", "exp"),
        "work": ("laptop", "backpack", "briefcase", "openroad", "sefton", "esquire"),
        "gift": ("harry potter", "batman", "personalise", "spinner", "set"),
    }

    scored = []
    near_misses = []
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
            near_misses.append(p)
            continue
        if effective_max is not None and price > 0 and price > effective_max:
            near_misses.append(p)
            continue

        score = float(fuzz.WRatio(q, hay)) if q else 55.0
        # Exact token bonus for SKUs and collection names
        for tok in q_tokens:
            if tok in hay:
                score += 6.0

        if q_vec:
            vec_key = str(p.get("sku") or p.get("url") or "")
            if vec_key in VECTOR_INDEX:
                score += _cosine(q_vec, VECTOR_INDEX[vec_key]) * 35.0

        if shell in ("hard", "hardside") or "hard" in q:
            if any(k in hay for k in ("hard", "polycarbonate", "curv", "roxkin", "hs ", "spinner")):
                score += 18.0
        if shell in ("soft", "softside") or "soft" in q:
            if any(k in hay for k in ("soft", "nylon", "polyester", "fabric")):
                score += 18.0
        if "expand" in q or "exp" in q:
            if "exp" in hay or "expand" in hay:
                score += 15.0
        if trip in trip_hints and any(h in hay for h in trip_hints[trip]):
            score += 14.0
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

    shown = [item for _, _, _, item in scored[: max(1, min(limit, 12))]]
    if not shown and near_misses:
        shown = near_misses[: min(limit, 4)]

    LAST_RESULTS[session_id] = shown
    st["last_skus"] = [str(x.get("sku") or x.get("sku_official") or "") for x in shown if x]

    return {
        "total_found": len(scored),
        "used_nearest_alternatives": len(scored) == 0 and len(shown) > 0,
        "applied_filters": {
            "category": cat,
            "color": col or None,
            "size_query": sz or None,
            "shell_preference": shell or None,
            "trip_type": trip or None,
            "min_price_inr": min_price_inr,
            "max_price_inr": effective_max,
            "sort_by": sort_by,
        },
        "products": [_serialize_product(x) for x in shown],
    }


def compare_products(session_id: str, skus_or_names: list[str]) -> dict:
    """Compare up to 4 Samsonite India products (or the last shown items if empty)."""
    st = _state(session_id)
    targets = skus_or_names or st.get("last_skus", [])[:3]
    found = []
    for ref in targets[:4]:
        p = _find_product(ref)
        if p:
            found.append(_serialize_product(p))
    if not found and LAST_RESULTS.get(session_id):
        found = [_serialize_product(p) for p in LAST_RESULTS[session_id][:3]]
    return {"count": len(found), "comparison": found}


def _cart_summary(session_id: str) -> dict:
    cart = CARTS.setdefault(session_id, [])
    subtotal = sum(_clean_price(i.get("price_inr")) * int(i.get("qty") or 1) for i in cart)
    threshold = int((STORE_INFO.get("promo_terms") or {}).get("cart_threshold_inr") or 15000)
    remaining_for_threshold = max(0, threshold - subtotal) if subtotal > 0 else threshold
    return {
        "items": cart,
        "item_count": sum(int(i.get("qty") or 1) for i in cart),
        "bag_total_inr": subtotal,
        "promo_threshold_inr": threshold,
        "amount_away_from_threshold_inr": remaining_for_threshold,
        "promo_note": (
            "Cart meets threshold check (verify exclusions on discounted items)."
            if subtotal >= threshold
            else f"Add Rs. {remaining_for_threshold:,} more in non-discounted items to check Rs. {threshold:,} cart-offer eligibility."
        ),
    }


def add_to_cart(session_id: str, sku: str, size: str = "", quantity: int = 1) -> dict:
    """Add a Samsonite India product (and optional size) to the session bag."""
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
            "name": prod.get("name") or prod_sku,
            "size": eff_size,
            "price_inr": _clean_price(prod.get("price_inr")),
            "qty": qty,
        })
    summary = _cart_summary(session_id)
    return {"status": "added", "item": prod.get("name") or prod_sku, "size": eff_size, **summary}


def update_cart_qty(session_id: str, sku: str, quantity: int, size: str = "") -> dict:
    """Update quantity of an item in the session bag (0 removes it)."""
    cart = CARTS.setdefault(session_id, [])
    key_q = (sku or "").strip().lower()
    kept = []
    updated = False
    for item in cart:
        matches = str(item.get("sku", "")).lower() == key_q and (not size or str(item.get("size", "")).lower() == size.lower())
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
    """Remove an item from the session bag."""
    return update_cart_qty(session_id, sku=sku, quantity=0, size=size)


def clear_cart(session_id: str) -> dict:
    """Empty the session bag."""
    CARTS[session_id] = []
    return {"status": "cleared", **_cart_summary(session_id)}


def get_store_info(session_id: str = "default", topic: str = "all") -> dict:
    """Return official Samsonite India policies, fraud alerts, promos, warranty, shipping, and support details."""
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
    """Return the recommended official Samsonite India escalation channel and preparation checklist."""
    kind = (issue_type or "general").strip().lower()
    sup = STORE_INFO.get("support") or {}
    if any(k in kind for k in ("order", "track", "delivery", "shipping", "return", "refund")):
        return {
            "channel_email": sup.get("email_orders", "ecomservice.in@samsonite.com"),
            "phone": sup.get("phone", "+91 9370954059"),
            "hours": sup.get("hours", "Mon-Sun, 10:00 AM - 9:00 PM IST"),
            "checklist": ["Order ID", "SKU / product name", "Delivery PIN code", "Invoice copy"],
        }
    if any(k in kind for k in ("warranty", "repair", "damage", "transit", "wecare")):
        return {
            "channel_email": sup.get("email_general", "service@samsonite.com"),
            "phone": sup.get("phone", "+91 9370954059"),
            "hours": sup.get("hours", "Mon-Sun, 10:00 AM - 9:00 PM IST"),
            "checklist": ["Purchase invoice / guarantee card", "SKU & batch code", "Clear photos of damage", "Nearest store/service centre"],
        }
    if any(k in kind for k in ("corporate", "bulk", "b2b")):
        return {
            "channel_email": sup.get("email_corporate", "CorporateSales.India@samsonite.com"),
            "checklist": ["Estimated quantity", "Preferred collections/sizes", "Delivery city", "Target timeline"],
        }
    return {
        "channel_email": sup.get("email_general", "service@samsonite.com"),
        "phone": sup.get("phone", "+91 9370954059"),
        "hours": sup.get("hours", "Mon-Sun, 10:00 AM - 9:00 PM IST"),
        "checklist": ["Query summary", "SKU (if applicable)", "Official website: https://www.samsonite.in/"],
    }


SYSTEM_INSTRUCTION = (
    "You are the official Samsonite India storefront assistant for https://www.samsonite.in/. "
    "Use search_products for shopping queries, compare_products for comparisons, "
    "add_to_cart / update_cart_qty / remove_from_cart / clear_cart for bag actions, "
    "get_store_info for official policies/promos/fraud alerts, and route_support_request for escalations. "
    "Ground all SKUs, prices, and policy facts in tool results; never invent numbers. "
    "For off-topic requests (coding, math, trivia, politics), refuse briefly in one sentence and redirect to Samsonite India."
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


HTML_PAGE = """<!DOCTYPE html>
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
    .nav-pills { display: flex; gap: 18px; font-size: 11px; letter-spacing: 0.12em; text-transform: uppercase; flex-wrap: wrap; }
    .nav-pills button { background: none; border: none; border-bottom: 2px solid transparent; padding: 6px 0; cursor: pointer; font-weight: 600; color: #111; }
    .nav-pills button:hover { border-bottom-color: #111; }
    .bag-btn { background: #111; color: #fff; border: none; padding: 9px 16px; font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; cursor: pointer; }
    .container { max-width: 1080px; margin: 20px auto; padding: 0 16px; display: flex; flex-direction: column; gap: 14px; }
    .chat-box { background: #fff; border: 1px solid #e5e5e5; min-height: 62vh; max-height: 68vh; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 14px; }
    .msg { max-width: 82%; padding: 12px 16px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; word-break: break-word; }
    .user { align-self: flex-end; background: #111; color: #fff; }
    .bot { align-self: flex-start; background: #fafafa; border: 1px solid #e5e5e5; }
    .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; }
    .card { background: #fff; border: 1px solid #e5e5e5; padding: 14px; display: flex; flex-direction: column; gap: 8px; }
    .card img { width: 100%; height: 170px; object-fit: contain; background: #fff; }
    .img-placeholder { width: 100%; height: 170px; display: flex; align-items: center; justify-content: center; background: #f8f8f8; color: #777; font-size: 11px; letter-spacing: 0.06em; text-transform: uppercase; border: 1px dashed #e0e0e0; }
    .stock { font-size: 11px; color: #0f766e; font-weight: 600; }
    .line { font-size: 11px; color: #666; text-transform: uppercase; letter-spacing: 0.06em; }
    .title { font-size: 14px; font-weight: 700; color: #111; text-decoration: none; }
    .price { font-size: 15px; font-weight: 700; }
    .sizes { display: flex; flex-wrap: wrap; gap: 6px; }
    .size-chip { border: 1px solid #ccc; background: #fff; padding: 4px 8px; font-size: 11px; cursor: pointer; }
    .size-chip.active { border-color: #111; background: #111; color: #fff; }
    .specs { font-size: 12px; color: #333; line-height: 1.45; border-top: 1px solid #efefef; padding-top: 8px; }
    .add-btn { margin-top: auto; background: #111; color: #fff; border: none; padding: 11px; font-size: 12px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; cursor: pointer; }
    .composer { display: flex; gap: 10px; background: #fff; border: 1px solid #e5e5e5; padding: 12px; }
    .composer input { flex: 1; border: 1px solid #ccc; padding: 12px; font-size: 14px; }
    .composer button { background: #111; color: #fff; border: none; padding: 0 24px; font-weight: 700; text-transform: uppercase; cursor: pointer; }
    .composer button:disabled { opacity: 0.6; cursor: not-allowed; }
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
      <button type="button" onclick="quickAsk('Cabin spinner luggage under 20000')">Luggage</button>
      <button type="button" onclick="quickAsk('Show work backpacks')">Backpacks</button>
      <button type="button" onclick="quickAsk('Show bags and duffles')">Bags</button>
      <button type="button" onclick="quickAsk('Show accessories')">Accessories</button>
      <button type="button" onclick="quickAsk('Return policy, warranty, and official site alert')">Policies</button>
    </div>
    <button type="button" class="bag-btn" id="bagBtn" onclick="openBag()">Bag (0)</button>
  </div>

  <div class="container">
    <div class="chat-box" id="chatBox">
      <div class="msg bot">Welcome to Samsonite India. Ask naturally, e.g. "cabin bag for IndiGo under Rs. 18k", "compare the last two", "return and refund policy", or "warranty claim help".</div>
    </div>
    <form class="composer" id="form" action="javascript:void(0);" onsubmit="return false;">
      <input id="input" type="text" autocomplete="off" placeholder="Ask about collections, sizes (55/68/79 cm), comparisons, offers, or support..." />
      <button id="sendBtn" type="submit">Send</button>
    </form>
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
        <button type="button" class="primary" onclick="closeBag()">Continue Shopping</button>
      </div>
    </div>
  </div>

  <script>
    const sid = "s_" + Math.random().toString(36).slice(2, 9);
    const chatBox = document.getElementById("chatBox");
    const form = document.getElementById("form");
    const inputEl = document.getElementById("input");
    const sendBtn = document.getElementById("sendBtn");
    const selectedSizes = {};
    let currentCart = [];
    let promoNote = "";
    let isSending = false;

    function escHtml(s) {
      return String(s || "").replace(/[&<>"']/g, function(m) {
        return { "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[m];
      });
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

          const remBtn = document.createElement("button");
          remBtn.type = "button";
          remBtn.className = "mini-btn";
          remBtn.textContent = "Remove";
          remBtn.addEventListener("click", function() {
            send("Remove " + (i.sku || "") + " from cart");
            closeBag();
          });

          right.appendChild(priceSpan);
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

    function addMsg(text, role) {
      const div = document.createElement("div");
      div.className = "msg " + role;
      div.textContent = String(text || "").split("**").join("");
      chatBox.appendChild(div);
      chatBox.scrollTop = chatBox.scrollHeight;
      return div;
    }

    function renderCards(products) {
      if (!Array.isArray(products) || !products.length) return;
      const grid = document.createElement("div");
      grid.className = "grid";

      products.forEach(function(p, idx) {
        const rawSku = String(p.sku || p.sku_official || ("item_" + idx));
        const skuCode = String(p.sku_official || p.sku || "");
        const sizes = Array.isArray(p.sizes_available) ? p.sizes_available : [];
        const rawPrice = Number(p.price_inr || 0);
        const priceLabel = rawPrice > 0 ? ("Rs. " + rawPrice.toLocaleString("en-IN")) : "Check site for price";
        const cleanCol = (p.color && String(p.color).trim().length > 1) ? String(p.color).trim() : "";
        const imgUrl = (p.image && String(p.image).startsWith("http")) ? ("/img?url=" + encodeURIComponent(p.image)) : "";
        const safeUrl = (p.url && String(p.url).startsWith("http")) ? escHtml(p.url) : "#";

        const card = document.createElement("div");
        card.className = "card";
        card.innerHTML =
          '<div class="stock">' + (p.in_stock !== false ? "In Stock" : "Out of Stock") + '</div>' +
          (imgUrl
            ? '<a href="' + safeUrl + '" target="_blank" rel="noopener"><img class="p-img" src="' + imgUrl + '" alt="' + escHtml(p.name) + '"/></a>'
            : '<div class="img-placeholder">Image unavailable</div>') +
          '<div class="line">' + escHtml(p.brand_line || "Samsonite") + '</div>' +
          '<a class="title" href="' + safeUrl + '" target="_blank" rel="noopener">' + escHtml(p.name) + '</a>' +
          '<div class="price">' + priceLabel + (p.discount_pct ? (' <span style="font-size:12px; color:#0f766e;">(' + escHtml(p.discount_pct) + '% off)</span>') : '') + '</div>' +
          '<div class="sizes"></div>' +
          '<div class="specs">' +
            (skuCode ? '<strong>SKU:</strong> ' + escHtml(skuCode) + '<br/>' : '') +
            (cleanCol ? '<strong>Colour:</strong> ' + escHtml(cleanCol) + '<br/>' : '') +
            (p.material ? '<strong>Material:</strong> ' + escHtml(p.material) + '<br/>' : '') +
            (p.size_cm ? '<strong>Dimension:</strong> ' + escHtml(p.size_cm) + '<br/>' : '') +
            (p.volume ? '<strong>Volume:</strong> ' + escHtml(p.volume) + '<br/>' : '') +
            (p.weight ? '<strong>Weight:</strong> ' + escHtml(p.weight) + '<br/>' : '') +
            (p.warranty ? '<strong>Warranty:</strong> ' + escHtml(p.warranty) : '') +
          '</div>' +
          '<button type="button" class="add-btn">Add to Cart</button>';

        const imgEl = card.querySelector("img.p-img");
        if (imgEl) {
          imgEl.addEventListener("error", function() {
            const ph = document.createElement("div");
            ph.className = "img-placeholder";
            ph.textContent = "Image unavailable";
            if (imgEl.parentNode) imgEl.parentNode.replaceChild(ph, imgEl);
          });
        }

        const szBox = card.querySelector(".sizes");
        sizes.forEach(function(s, i) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "size-chip" + (i === 0 ? " active" : "");
          b.textContent = String(s);
          if (i === 0) selectedSizes[rawSku] = String(s);
          b.onclick = function() {
            szBox.querySelectorAll(".size-chip").forEach(function(x) { x.classList.remove("active"); });
            b.classList.add("active");
            selectedSizes[rawSku] = String(s);
          };
          szBox.appendChild(b);
        });

        card.querySelector(".add-btn").onclick = function() {
          const sz = selectedSizes[rawSku] || "";
          send("Add " + (p.name || rawSku) + " (" + rawSku + ")" + (sz ? " size " + sz : "") + " to cart");
        };

        grid.appendChild(card);
      });

      chatBox.appendChild(grid);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    async function send(text) {
      const cleanText = String(text || "").trim();
      if (!cleanText || isSending) return;
      isSending = true;
      sendBtn.disabled = true;

      addMsg(cleanText, "user");
      const pendingBubble = addMsg("Searching Samsonite India...", "bot");

      try {
        const res = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: sid, message: cleanText })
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

        pendingBubble.textContent = String(data.reply || "No response received.").split("**").join("");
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
      if (!val) return false;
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
  </script>
</body>
</html>
"""


class ChatRequest(BaseModel):
    session_id: str
    message: str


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
        "store_info_keys": list(STORE_INFO.keys()) if isinstance(STORE_INFO, dict) else [],
    }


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
        if HARD_OFFTOPIC_RE.search(msg):
            summary = _cart_summary(req.session_id)
            return {
                "reply": "I can only assist with Samsonite India luggage, bags, comparisons, cart updates, and official store policies.",
                "products": [],
                "cart": summary["items"],
                "promo_note": summary["promo_note"],
            }

        LAST_RESULTS[req.session_id] = []
        chat = get_chat(req.session_id)

        resp = None
        last_err = None
        for attempt in range(4):
            try:
                resp = chat.send_message(f"[session_id={req.session_id}] {msg}")
                break
            except Exception as exc:
                last_err = exc
                err_txt = str(exc)
                if any(tok in err_txt for tok in ("429", "500", "502", "503", "504", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
                    time.sleep(2 * (attempt + 1))
                    continue
                raise

        if resp is None:
            if CATALOG:
                search_products(req.session_id, query=msg, limit=6)
                products = LAST_RESULTS.get(req.session_id, [])
                summary = _cart_summary(req.session_id)
                if products:
                    names = ", ".join(p.get("name", "Item") for p in products[:4])
                    return {
                        "reply": f"Our AI assistant is temporarily busy, but here are matching Samsonite India products: {names}.",
                        "products": products,
                        "cart": summary["items"],
                        "promo_note": summary["promo_note"],
                    }
            raise last_err

        reply = (resp.text or "").strip()
        products = LAST_RESULTS.get(req.session_id, [])

        if not reply and products:
            names = ", ".join(p.get("name", "Item") for p in products[:4])
            reply = f"Here are matching Samsonite India options: {names}."
        elif not reply and CATALOG:
            search_products(req.session_id, query=msg, limit=6)
            products = LAST_RESULTS.get(req.session_id, [])
            if products:
                names = ", ".join(p.get("name", "Item") for p in products[:4])
                reply = f"Here are matching Samsonite India options: {names}."
            else:
                reply = "No exact match was found. Share your trip length, cabin vs. check-in preference, or budget and I can suggest the closest options."

        filtered_products = _filter_products_to_reply(reply, products)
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
