import json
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


CATALOG: list[dict] = _load_catalog()

SITE_INFO_FILE = os.environ.get("SITE_INFO_FILE", "site_info.json")
STORE_INFO: dict = {
    "official_website": "https://www.samsonite.in/",
    "fake_website_alert": "www.samsonite.in is the only official Samsonite website in India.",
    "shipping": "Free shipping on all orders (*T&C apply); standard delivery within 5 working days.",
    "returns_and_exchanges": "7-day domestic return policy for unused items in original packaging with invoice. No direct online exchanges.",
    "refunds": "Online-paid refunds typically take 10-15 working days after warehouse receipt.",
    "warranty": "Official Samsonite warranty applies by collection.",
    "support": {
        "phone": "+91 9370954059",
        "email_general": "service@samsonite.com",
        "email_orders": "ecomservice.in@samsonite.com",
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

ALLOWED_IMG_HOSTS = (
    "samsonite.in",
    "www.samsonite.in",
    "scene7.com",
    "amazonaws.com",
    "cloudfront.net",
)

OFFTOPIC_RE = re.compile(
    r"\b(capital of|prime minister|president|weather|stock|crypto|movie|recipe|code|python|sql|math|history|cricket|football)\b",
    re.I,
)
DOMAIN_RE = re.compile(
    r"\b(samsonite|westmere|luggage|hard\s*luggage|hardside|softside|spinner|backpack|bag|duffle|accessories|personalise|personalisation|sku|mrp|warranty|wecare|size|55\s*cm|68\s*cm|79\s*cm|cart|return|refund|exchange|shipping|delivery|store|policy|fake|fraud|promo|offer|discount|order|track)\b",
    re.I,
)

# 1x1 transparent PNG fallback so broken external images never trigger console errors
TRANSPARENT_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00"
    b"\x00\x00\x02\x00\x01\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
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
    if "back" in c or "laptop" in c:
        return "backpack"
    if "duff" in c or "bag" in c:
        return "duffle"
    if "acc" in c or "tag" in c or "sleeve" in c:
        return "accessories"
    if "lug" in c or "spinner" in c or "trunk" in c:
        return "luggage"
    return c


def search_products(
    session_id: str,
    query: str = "",
    category: Optional[str] = None,
    color: Optional[str] = None,
    size_query: Optional[str] = None,
    max_price_inr: Optional[int] = None,
    limit: int = 8,
) -> dict:
    """Search Samsonite India catalog by query, category, colour, size (e.g. 55 cm, 68 cm, 79 cm), or budget."""
    q = (query or "").strip().lower()
    cat = _norm_cat(category)
    col = (color or "").strip().lower()
    sz = (size_query or "").strip().lower()

    scored = []
    for p in CATALOG:
        item_cat = str(p.get("category", "")).lower()
        if cat and cat not in item_cat:
            continue
        price = _clean_price(p.get("price_inr"))
        if max_price_inr is not None and price > 0 and price > max_price_inr:
            continue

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

        score = float(fuzz.WRatio(q, hay)) if q else 50.0
        if "hard" in q and any(k in hay for k in ("hard", "polycarbonate", "curv", "roxkin", "spinner")):
            score += 20.0
        if col:
            score += 25.0 if col in clean_col.lower() else -10.0
        if sz:
            score += 25.0 if sz in sizes_blob or sz in hay else -10.0
        scored.append((score, p))

    scored.sort(key=lambda x: x[0], reverse=True)
    shown = [item for _, item in scored[: max(1, min(limit, 12))]]
    LAST_RESULTS[session_id] = shown

    return {
        "total_found": len(scored),
        "products": [
            {
                "sku": x.get("sku") or "",
                "sku_official": x.get("sku_official") or "",
                "brand_line": x.get("brand_line") or "Samsonite",
                "name": x.get("name") or "",
                "color": _clean_color(x.get("color")),
                "material": x.get("material") or "",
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
            for x in shown
        ],
    }


def add_to_cart(session_id: str, sku: str, size: str = "", quantity: int = 1) -> dict:
    """Add a Samsonite India product (and optional size) to the session bag."""
    qty = max(1, int(quantity or 1))
    sku_q = (sku or "").strip().lower()
    prod = next(
        (
            p
            for p in CATALOG
            if str(p.get("sku", "")).lower() == sku_q
            or str(p.get("sku_official", "")).lower() == sku_q
        ),
        None,
    )
    if not prod:
        return {"status": "error", "message": f"Product {sku} not found in catalog."}

    cart = CARTS.setdefault(session_id, [])
    prod_sku = str(prod.get("sku") or prod.get("sku_official") or "")
    key = f"{prod_sku}::{size}"
    existing = next((c for c in cart if c["key"] == key), None)
    if existing:
        existing["qty"] += qty
    else:
        cart.append({
            "key": key,
            "sku": prod_sku,
            "name": prod.get("name") or prod_sku,
            "size": size,
            "price_inr": _clean_price(prod.get("price_inr")),
            "qty": qty,
        })
    return {
        "status": "added",
        "item": prod.get("name") or prod_sku,
        "size": size,
        "bag_total_inr": sum(i["price_inr"] * i["qty"] for i in cart),
    }


def get_store_info(topic: str = "all") -> dict:
    """Return official Samsonite India policies, fraud alerts, promos, warranty, shipping, and support details."""
    t = (topic or "all").strip().lower()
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
    return {k: STORE_INFO[k] for k in keys if k in STORE_INFO}


SYSTEM_INSTRUCTION = (
    "You are strictly the official Samsonite India storefront assistant for https://www.samsonite.in/. "
    "Answer ONLY questions about Samsonite India products, collections, SKUs, colours, sizes (e.g. Small 55 cm, Medium 68 cm, Large 79 cm), "
    "dimensions, volume, weight, warranty/WeCare, personalisation, pricing, promotions, bag/cart updates, fake-site alerts, and official store policies. "
    "Refuse any question outside Samsonite India in one short sentence and redirect to Samsonite India. "
    "Always call search_products for product questions and get_store_info for policy/support/fraud/promo questions."
)


def get_chat(session_id: str):
    if session_id not in SESSIONS:
        SESSIONS[session_id] = client.chats.create(
            model=MODEL_NAME,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[search_products, add_to_cart, get_store_info],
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
    .msg { max-width: 82%; padding: 12px 16px; font-size: 14px; line-height: 1.5; white-space: pre-wrap; }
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
    .modal-backdrop { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.45); z-index: 30; align-items: center; justify-content: center; }
    .modal-backdrop.open { display: flex; }
    .modal { background: #fff; width: min(440px, 92vw); max-height: 80vh; overflow-y: auto; padding: 20px; border: 1px solid #ddd; display: flex; flex-direction: column; gap: 12px; }
    .modal h3 { margin: 0; font-size: 16px; letter-spacing: 0.06em; text-transform: uppercase; }
    .cart-item { display: flex; justify-content: space-between; font-size: 13px; border-bottom: 1px solid #eee; padding: 8px 0; }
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
      <button type="button" onclick="quickAsk('Show luggage spinners')">Luggage</button>
      <button type="button" onclick="quickAsk('Show backpacks')">Backpacks</button>
      <button type="button" onclick="quickAsk('Show bags and duffles')">Bags</button>
      <button type="button" onclick="quickAsk('Show accessories')">Accessories</button>
      <button type="button" onclick="quickAsk('Personalisation options and return policy')">Policies</button>
    </div>
    <button type="button" class="bag-btn" id="bagBtn" onclick="openBag()">Bag (0)</button>
  </div>

  <div class="container">
    <div class="chat-box" id="chatBox">
      <div class="msg bot">Welcome to Samsonite India. Ask by collection, colour, size (55 cm, 68 cm, 79 cm), SKU, warranty, shipping/returns, or offers.</div>
    </div>
    <form class="composer" id="form">
      <input id="input" placeholder="Search Samsonite India (e.g. Cabin spinner 55 cm, return policy, warranty)..." required />
      <button type="submit">Send</button>
    </form>
  </div>

  <div class="modal-backdrop" id="bagModal" onclick="if(event.target===this) closeBag()">
    <div class="modal">
      <h3>Your Bag</h3>
      <div id="bagItems">Your bag is empty.</div>
      <div id="bagTotal" style="font-weight:700; font-size:14px;"></div>
      <div class="modal-actions">
        <button type="button" onclick="closeBag()">Close</button>
        <button type="button" class="primary" onclick="closeBag()">Continue Shopping</button>
      </div>
    </div>
  </div>

  <script>
    const sid = "s_" + Math.random().toString(36).slice(2, 9);
    const chatBox = document.getElementById("chatBox");
    const selectedSizes = {};
    let currentCart = [];

    function escHtml(s) {
      return String(s || "").replace(/[&<>"']/g, m => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[m]));
    }

    function openBag() {
      const box = document.getElementById("bagItems");
      const tot = document.getElementById("bagTotal");
      if (!currentCart.length) {
        box.textContent = "Your bag is empty.";
        tot.textContent = "";
      } else {
        box.innerHTML = currentCart.map(i => `
          <div class="cart-item">
            <div><strong>${escHtml(i.name)}</strong>${i.size ? " (" + escHtml(i.size) + ")" : ""} × ${Number(i.qty) || 1}</div>
            <div>₹${((Number(i.price_inr) || 0) * (Number(i.qty) || 1)).toLocaleString("en-IN")}</div>
          </div>
        `).join("");
        const sum = currentCart.reduce((acc, i) => acc + (Number(i.price_inr) || 0) * (Number(i.qty) || 1), 0);
        tot.textContent = `Subtotal: ₹${sum.toLocaleString("en-IN")}`;
      }
      document.getElementById("bagModal").classList.add("open");
    }

    function closeBag() {
      document.getElementById("bagModal").classList.remove("open");
    }

    function addMsg(text, role) {
      const div = document.createElement("div");
      div.className = "msg " + role;
      div.textContent = text;
      chatBox.appendChild(div);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    function renderCards(products) {
      if (!Array.isArray(products) || !products.length) return;
      const grid = document.createElement("div");
      grid.className = "grid";

      products.forEach((p, idx) => {
        const rawSku = String(p.sku || p.sku_official || `item_${idx}`);
        const skuCode = String(p.sku_official || p.sku || "");
        const sizes = Array.isArray(p.sizes_available) ? p.sizes_available : [];
        const rawPrice = Number(p.price_inr || 0);
        const priceLabel = rawPrice > 0 ? `₹${rawPrice.toLocaleString("en-IN")}` : "Check site for price";
        const cleanCol = (p.color && String(p.color).trim().length > 1) ? String(p.color).trim() : "";
        const imgUrl = (p.image && String(p.image).startsWith("http")) ? `/img?url=${encodeURIComponent(p.image)}` : "";
        const safeUrl = (p.url && String(p.url).startsWith("http")) ? escHtml(p.url) : "#";

        const card = document.createElement("div");
        card.className = "card";
        card.innerHTML = `
          <div class="stock">${p.in_stock !== false ? "• In Stock" : "Out of Stock"}</div>
          ${imgUrl
            ? `<a href="${safeUrl}" target="_blank" rel="noopener"><img src="${imgUrl}" alt="${escHtml(p.name)}" onerror="this.outerHTML='<div class=\\'img-placeholder\\'>Image unavailable</div>'"/></a>`
            : `<div class="img-placeholder">Image unavailable</div>`}
          <div class="line">${escHtml(p.brand_line || "Samsonite")}</div>
          <a class="title" href="${safeUrl}" target="_blank" rel="noopener">${escHtml(p.name)}</a>
          <div class="price">${priceLabel}</div>
          <div class="sizes"></div>
          <div class="specs">
            ${skuCode ? `<strong>SKU:</strong> ${escHtml(skuCode)}<br/>` : ""}
            ${cleanCol ? `<strong>Colour:</strong> ${escHtml(cleanCol)}<br/>` : ""}
            ${p.size_cm ? `<strong>Dimension:</strong> ${escHtml(p.size_cm)}<br/>` : ""}
            ${p.volume ? `<strong>Volume:</strong> ${escHtml(p.volume)}<br/>` : ""}
            ${p.weight ? `<strong>Weight:</strong> ${escHtml(p.weight)}<br/>` : ""}
            ${p.warranty ? `<strong>Warranty:</strong> ${escHtml(p.warranty)}` : ""}
          </div>
          <button type="button" class="add-btn">Add to Cart</button>
        `;

        const szBox = card.querySelector(".sizes");
        sizes.forEach((s, i) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "size-chip" + (i === 0 ? " active" : "");
          b.textContent = String(s);
          if (i === 0) selectedSizes[rawSku] = String(s);
          b.onclick = () => {
            szBox.querySelectorAll(".size-chip").forEach(x => x.classList.remove("active"));
            b.classList.add("active");
            selectedSizes[rawSku] = String(s);
          };
          szBox.appendChild(b);
        });

        card.querySelector(".add-btn").onclick = () => {
          const sz = selectedSizes[rawSku] || "";
          send(`Add ${p.name || rawSku} (${rawSku})${sz ? " size " + sz : ""} to cart`);
        };

        grid.appendChild(card);
      });

      chatBox.appendChild(grid);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    async function send(text) {
      addMsg(text, "user");
      try {
        const res = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: sid, message: text })
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          addMsg("Error: " + (data.detail || res.statusText || "Request failed"), "bot");
          return;
        }
        addMsg(data.reply || "No response received.", "bot");
        renderCards(data.products || []);
        currentCart = data.cart || [];
        const totalQty = currentCart.reduce((acc, item) => acc + (Number(item.qty) || 1), 0);
        document.getElementById("bagBtn").textContent = `Bag (${totalQty})`;
      } catch (err) {
        addMsg("Network error: " + err.message, "bot");
      }
    }

    function quickAsk(q) { send(q); }

    document.getElementById("form").addEventListener("submit", e => {
      e.preventDefault();
      const inp = document.getElementById("input");
      const val = inp.value.trim();
      if (val) {
        send(val);
        inp.value = "";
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
        if OFFTOPIC_RE.search(msg) and not DOMAIN_RE.search(msg):
            return {
                "reply": "I can only assist with Samsonite India products, specifications, sizes, cart items, and official store policies.",
                "products": [],
                "cart": CARTS.get(req.session_id, []),
            }

        LAST_RESULTS[req.session_id] = []
        chat = get_chat(req.session_id)

        resp = None
        last_err = None
        for attempt in range(3):
            try:
                resp = chat.send_message(f"[session_id={req.session_id}] {msg}")
                break
            except Exception as exc:
                last_err = exc
                err_txt = str(exc)
                if "503" in err_txt or "UNAVAILABLE" in err_txt:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise

        if resp is None:
            if CATALOG:
                search_products(req.session_id, query=msg, limit=6)
                products = LAST_RESULTS.get(req.session_id, [])
                if products:
                    names = ", ".join(p.get("name", "Item") for p in products[:4])
                    return {
                        "reply": f"Our AI assistant is temporarily busy, but here are matching Samsonite India products: {names}.",
                        "products": products,
                        "cart": CARTS.get(req.session_id, []),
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
                reply = "No matching Samsonite India products were found. Try searching by collection, colour, size (55 cm, 68 cm, 79 cm), or SKU."

        return {
            "reply": reply,
            "products": products,
            "cart": CARTS.get(req.session_id, []),
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))
