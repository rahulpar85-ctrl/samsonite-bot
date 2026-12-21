import json
import os
import re
import traceback
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from google import genai
from google.genai import types
from pydantic import BaseModel
from rapidfuzz import fuzz

app = FastAPI(title="Samsonite India Interactive Assistant")

API_KEY = os.environ.get("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
client = genai.Client(api_key=API_KEY)

CATALOG_FILE = "catalog.json"
CATALOG: list[dict] = []
if os.path.exists(CATALOG_FILE):
    with open(CATALOG_FILE, "r", encoding="utf-8") as f:
        loaded_catalog = json.load(f)
        if isinstance(loaded_catalog, list):
            CATALOG = loaded_catalog

SITE_INFO_FILE = "site_info.json"
STORE_INFO: dict = {
    "official_website": "https://www.samsonite.in/",
    "shipping": "Free shipping on all orders (*T&C apply); delivery within 5 days on confirmation.",
    "returns": "7-day return policy for unused domestic orders in original packaging with invoice.",
    "warranty": "Official Samsonite warranty applies by collection (including Lifetime Global Warranty on eligible lines).",
    "support": "service@samsonite.com | +91 9370954059",
}
if os.path.exists(SITE_INFO_FILE):
    with open(SITE_INFO_FILE, "r", encoding="utf-8") as f:
        loaded_info = json.load(f)
        if isinstance(loaded_info, dict) and loaded_info:
            STORE_INFO = loaded_info

CARTS: dict[str, list[dict]] = {}
SESSIONS: dict[str, object] = {}
LAST_RESULTS: dict[str, list[dict]] = {}

OFFTOPIC_RE = re.compile(
    r"\b(capital of|prime minister|president|weather|stock|crypto|movie|recipe|code|python|sql|math|history|cricket|football)\b",
    re.I,
)
DOMAIN_RE = re.compile(
    r"\b(samsonite|westmere|luggage|hard\s*luggage|hardside|softside|spinner|backpack|bag|duffle|accessories|personalise|sku|mrp|warranty|size|55\s*cm|68\s*cm|79\s*cm|cart|return|shipping|store|policy)\b",
    re.I,
)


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
        price = int(p.get("price_inr") or 0)
        if max_price_inr is not None and price > 0 and price > max_price_inr:
            continue

        sizes_blob = " ".join(p.get("sizes_available") or []).lower()
        hay = " ".join([
            str(p.get("brand_line", "")),
            str(p.get("name", "")),
            str(p.get("sku", "")),
            str(p.get("sku_official", "")),
            str(p.get("color", "")),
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
            score += 25.0 if col in str(p.get("color", "")).lower() else -10.0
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
                "sku": x.get("sku"),
                "sku_official": x.get("sku_official"),
                "brand_line": x.get("brand_line"),
                "name": x.get("name"),
                "color": x.get("color"),
                "sizes_available": x.get("sizes_available"),
                "size_cm": x.get("size_cm"),
                "volume": x.get("volume"),
                "weight": x.get("weight"),
                "warranty": x.get("warranty"),
                "price_inr": x.get("price_inr"),
                "mrp_inr": x.get("mrp_inr"),
                "personalisation_available": x.get("personalisation_available"),
                "in_stock": x.get("in_stock", True),
                "url": x.get("url", ""),
                "image": x.get("image", ""),
            }
            for x in shown
        ],
    }


def add_to_cart(session_id: str, sku: str, size: str = "", quantity: int = 1) -> dict:
    """Add a Samsonite India product (and optional size) to the session bag."""
    prod = next(
        (
            p
            for p in CATALOG
            if str(p.get("sku", "")).lower() == sku.lower()
            or str(p.get("sku_official", "")).lower() == sku.lower()
        ),
        None,
    )
    if not prod:
        return {"status": "error", "message": f"Product {sku} not found in catalog."}
    cart = CARTS.setdefault(session_id, [])
    key = f"{prod['sku']}::{size}"
    existing = next((c for c in cart if c["key"] == key), None)
    if existing:
        existing["qty"] += quantity
    else:
        cart.append({
            "key": key,
            "sku": prod["sku"],
            "name": prod["name"],
            "size": size,
            "price_inr": int(prod.get("price_inr") or 0),
            "qty": quantity,
        })
    return {
        "status": "added",
        "item": prod["name"],
        "size": size,
        "bag_total_inr": sum(i["price_inr"] * i["qty"] for i in cart),
    }


def get_store_info() -> dict:
    """Return official Samsonite India policies, warranty, shipping, and support details."""
    return STORE_INFO


SYSTEM_INSTRUCTION = (
    "You are strictly the official Samsonite India storefront assistant for https://www.samsonite.in/. "
    "Answer ONLY questions about Samsonite India products, collections, SKUs, colours, sizes (e.g. Small 55 cm, Medium 68 cm, Large 79 cm), "
    "dimensions, volume, weight, warranty, personalisation, pricing, bag/cart updates, and official store policies. "
    "Refuse any question outside Samsonite India in one short sentence and redirect to Samsonite India. "
    "Always call search_products for product questions and get_store_info for policies."
)


def get_chat(session_id: str):
    if session_id not in SESSIONS:
        SESSIONS[session_id] = client.chats.create(
            model="gemini-3.5-flash-lite",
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
    .topbar { background: #fff; border-bottom: 1px solid #e5e5e5; padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; position: sticky; top: 0; z-index: 10; }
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
  </style>
</head>
<body>
  <div class="topbar">
    <div class="brand-logo">SAMSONITE</div>
    <div class="nav-pills">
      <button onclick="quickAsk('Show new arrivals')">New Arrivals</button>
      <button onclick="quickAsk('Show luggage spinners')">Luggage</button>
      <button onclick="quickAsk('Show backpacks')">Backpacks</button>
      <button onclick="quickAsk('Show bags and duffles')">Bags</button>
      <button onclick="quickAsk('Show accessories')">Accessories</button>
      <button onclick="quickAsk('Personalisation options and return policy')">Personalisation</button>
    </div>
    <button class="bag-btn" id="bagBtn">Bag (0)</button>
  </div>

  <div class="container">
    <div class="chat-box" id="chatBox">
      <div class="msg bot">Welcome to Samsonite India. Ask by collection, colour, size (55 cm, 68 cm, 79 cm), SKU, warranty, or store policy.</div>
    </div>
    <form class="composer" id="form">
      <input id="input" placeholder="Search Samsonite India (e.g. SBL Westmere brown 55 cm)..." required />
      <button type="submit">Send</button>
    </form>
  </div>

  <script>
    const sid = "s_" + Math.random().toString(36).slice(2, 9);
    const chatBox = document.getElementById("chatBox");
    const selectedSizes = {};

    function addMsg(text, role) {
      const div = document.createElement("div");
      div.className = "msg " + role;
      div.textContent = text;
      chatBox.appendChild(div);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    function renderCards(products) {
      if (!products || !products.length) return;
      const grid = document.createElement("div");
      grid.className = "grid";
      products.forEach(p => {
        const skuCode = p.sku_official || p.sku || "";
        const sizes = Array.isArray(p.sizes_available) ? p.sizes_available : [];
        const card = document.createElement("div");
        card.className = "card";
        card.innerHTML = `
          <div class="stock">${p.in_stock !== false ? "• In Stock" : "Out of Stock"}</div>
          <a href="${p.url || "#"}" target="_blank"><img src="${p.image || ""}" alt="${p.name || ""}" onerror="this.style.display='none'"/></a>
          <div class="line">${p.brand_line || "Samsonite"}</div>
          <a class="title" href="${p.url || "#"}" target="_blank">${p.name || ""}</a>
          <div class="price">₹${Number(p.price_inr || 0).toLocaleString("en-IN")}</div>
          <div class="sizes" id="sz_${p.sku || ""}"></div>
          <div class="specs">
            ${skuCode ? `<strong>SKU:</strong> ${skuCode}<br/>` : ""}
            ${p.color ? `<strong>Colour:</strong> ${p.color}<br/>` : ""}
            ${p.size_cm ? `<strong>Dimension:</strong> ${p.size_cm}<br/>` : ""}
            ${p.volume ? `<strong>Volume:</strong> ${p.volume}<br/>` : ""}
            ${p.weight ? `<strong>Weight:</strong> ${p.weight}<br/>` : ""}
            ${p.warranty ? `<strong>Warranty:</strong> ${p.warranty}` : ""}
          </div>
          <button class="add-btn" onclick="addBag('${p.sku || ""}','${String(p.name || "").replace(/'/g,"\\'")}')">Add to Cart</button>
        `;
        grid.appendChild(card);

        const szBox = card.querySelector(`#sz_${CSS.escape(p.sku || "")}`);
        sizes.forEach((s, i) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "size-chip" + (i === 0 ? " active" : "");
          b.textContent = s;
          if (i === 0) selectedSizes[p.sku] = s;
          b.onclick = () => {
            szBox.querySelectorAll(".size-chip").forEach(x => x.classList.remove("active"));
            b.classList.add("active");
            selectedSizes[p.sku] = s;
          };
          szBox.appendChild(b);
        });
      });
      chatBox.appendChild(grid);
      chatBox.scrollTop = chatBox.scrollHeight;
    }

    async function send(text) {
      addMsg(text, "user");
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
      const totalQty = (data.cart || []).reduce((acc, item) => acc + (item.qty || 1), 0);
      document.getElementById("bagBtn").textContent = `Bag (${totalQty})`;
    }

    function quickAsk(q) { send(q); }
    function addBag(sku, name) {
      const sz = selectedSizes[sku] || "";
      send(`Add ${name} (${sku})${sz ? " size " + sz : ""} to cart`);
    }

    document.getElementById("form").addEventListener("submit", e => {
      e.preventDefault();
      const inp = document.getElementById("input");
      if (inp.value.trim()) {
        send(inp.value.trim());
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
        "catalog_items": len(CATALOG),
        "store_info_keys": list(STORE_INFO.keys()) if isinstance(STORE_INFO, dict) else [],
    }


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

        if not CATALOG:
            return {
                "reply": "Catalog is currently empty on the server. Please upload catalog.json to the repository and redeploy.",
                "products": [],
                "cart": CARTS.get(req.session_id, []),
            }

        LAST_RESULTS[req.session_id] = []
        chat = get_chat(req.session_id)
        resp = chat.send_message(f"[session_id={req.session_id}] {msg}")

        reply = (resp.text or "").strip()
        products = LAST_RESULTS.get(req.session_id, [])

        if not reply and products:
            names = ", ".join(p.get("name", "Item") for p in products[:4])
            reply = f"Here are matching Samsonite India options: {names}."
        elif not reply:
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