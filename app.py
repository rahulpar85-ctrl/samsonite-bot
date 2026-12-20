import json
import math
import os
import re
import traceback
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from google import genai
from google.genai import types
from rapidfuzz import fuzz

app = FastAPI(title="Samsonite India Shopping Assistant")

API_KEY = os.environ.get("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY environment variable is not set.")
client = genai.Client(api_key=API_KEY)

CATALOG_FILE = "catalog.json"
CATALOG: list[dict] = []
if os.path.exists(CATALOG_FILE):
    with open(CATALOG_FILE, "r", encoding="utf-8") as f:
        CATALOG = json.load(f)

CARTS: dict[str, list[dict]] = {}
SESSIONS: dict[str, object] = {}
LAST_RESULTS: dict[str, list[dict]] = {}

STORE_INFO = {
    "official_website": "https://www.samsonite.in/",
    "shipping": "Free shipping on all orders (*T&C apply); standard delivery within 5 working days.",
    "returns": "7-day return policy for unused domestic orders in original packaging with invoice.",
    "warranty": "Official Samsonite warranty applies by collection. Contact service@samsonite.com.",
    "support_phone": "+91 9370954059 (Mon-Sun, 10:00 AM - 9:00 PM)",
}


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
    query: str,
    category: Optional[str] = None,
    max_price_inr: Optional[int] = None,
    discounted_only: Optional[bool] = None,
    limit: int = 8,
) -> dict:
    """Search the Samsonite India catalog using fuzzy matching and filters."""
    ncat = _norm_cat(category)
    q = (query or "").strip().lower()
    scored = []

    for item in CATALOG:
        price = int(item.get("price_inr") or 0)
        disc = int(item.get("discount_pct") or 0)
        if ncat and item.get("category") != ncat:
            continue
        if max_price_inr is not None and price > 0 and price > max_price_inr:
            continue
        if discounted_only and disc <= 0:
            continue

        haystack = " ".join([
            str(item.get("name", "")),
            str(item.get("collection", "")),
            str(item.get("category", "")),
            str(item.get("material", "")),
            str(item.get("sku", "")),
        ]).lower()
        score = float(fuzz.WRatio(q, haystack)) if q else 50.0
        if disc > 0 and ("sale" in q or "off" in q or "discount" in q or discounted_only):
            score += 15.0
        scored.append((score, item))

    scored.sort(key=lambda x: x[0], reverse=True)
    shown = [it for _, it in scored[: max(1, min(limit, 15))]]
    LAST_RESULTS[session_id] = shown

    return {
        "total_found": len(scored),
        "products": [
            {
                "sku": p["sku"],
                "name": p["name"],
                "category": p["category"],
                "price_inr": p["price_inr"],
                "discount_pct": p["discount_pct"],
                "material": p.get("material", ""),
                "size_cm": p.get("size_cm", ""),
            }
            for p in shown
        ],
    }


def add_to_cart(session_id: str, sku: str, quantity: int = 1) -> dict:
    """Add a product to the user's cart by SKU."""
    prod = next((p for p in CATALOG if p["sku"].lower() == sku.lower()), None)
    if not prod:
        return {"status": "error", "message": f"SKU {sku} not found"}
    cart = CARTS.setdefault(session_id, [])
    existing = next((c for c in cart if c["sku"] == prod["sku"]), None)
    if existing:
        existing["qty"] += quantity
    else:
        cart.append({"sku": prod["sku"], "name": prod["name"], "price_inr": prod["price_inr"], "qty": quantity})
    return {
        "status": "added",
        "item": prod["name"],
        "cart_total_inr": sum(i["price_inr"] * i["qty"] for i in cart),
    }


def get_store_info() -> dict:
    """Return official Samsonite India support, shipping, return, and warranty info."""
    return STORE_INFO


SYSTEM_INSTRUCTION = (
    "You are the official Samsonite India shopping assistant. "
    "Always call search_products for product questions and get_store_info for policies/support. "
    "Use exact product names, SKUs, and prices from tool results. Keep text replies brief (1-2 sentences)."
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
  <title>Samsonite India Assistant</title>
  <style>
    body { margin:0; font-family: Arial, sans-serif; background:#141414; display:flex; justify-content:center; align-items:center; height:100vh; }
    .app { width:100%; max-width:720px; height:92vh; background:#fff; display:flex; flex-direction:column; overflow:hidden; }
    .top { background:#1c1c1c; color:#fff; padding:14px 18px; display:flex; justify-content:space-between; align-items:center; }
    .msgs { flex:1; overflow-y:auto; padding:16px; background:#f7f7f7; display:flex; flex-direction:column; gap:12px; }
    .msg { padding:10px 14px; max-width:85%; font-size:14px; }
    .user { align-self:flex-end; background:#1c1c1c; color:#fff; }
    .bot { align-self:flex-start; background:#fff; border:1px solid #e5e5e5; }
    .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(210px,1fr)); gap:12px; }
    .card { background:#fff; border:1px solid #e5e5e5; padding:10px; display:flex; flex-direction:column; gap:6px; }
    .card img { width:100%; height:140px; object-fit:contain; }
    .name { font-weight:700; font-size:13px; color:#111; text-decoration:none; }
    .meta { font-size:11.5px; color:#555; }
    .price { font-weight:700; font-size:14px; }
    .bar { display:flex; gap:8px; padding:12px; border-top:1px solid #e5e5e5; background:#fff; }
    .bar input { flex:1; padding:10px; border:1px solid #ccc; }
    .bar button { background:#1c1c1c; color:#fff; border:none; padding:0 18px; font-weight:700; cursor:pointer; }
  </style>
</head>
<body>
  <div class="app">
    <div class="top">
      <strong>SAMSONITE INDIA</strong>
      <span id="bag">Bag (0)</span>
    </div>
    <div class="msgs" id="msgs">
      <div class="msg bot">Ask for luggage, backpacks, discounts, materials, or support.</div>
    </div>
    <form class="bar" id="form">
      <input id="inp" placeholder="Search Samsonite India..." required />
      <button type="submit">Send</button>
    </form>
  </div>
  <script>
    const sid = "s_" + Math.random().toString(36).slice(2, 9);
    const msgs = document.getElementById("msgs");
    function addMsg(txt, cls) {
      const d = document.createElement("div");
      d.className = "msg " + cls;
      d.textContent = txt;
      msgs.appendChild(d);
      msgs.scrollTop = msgs.scrollHeight;
    }
    function renderProducts(list) {
      if (!list || !list.length) return;
      const g = document.createElement("div");
      g.className = "grid";
      list.forEach(p => {
        const c = document.createElement("div");
        c.className = "card";
        c.innerHTML = `
          <a href="${p.url}" target="_blank"><img src="${p.image}" alt="${p.name}" onerror="this.style.display='none'"/></a>
          <a class="name" href="${p.url}" target="_blank">${p.name}</a>
          <div class="meta">${p.category}${p.material ? " · " + p.material : ""}${p.size_cm ? " · " + p.size_cm : ""}</div>
          <div class="price">₹${Number(p.price_inr || 0).toLocaleString("en-IN")}</div>
          <button onclick="addBag('${p.sku}','${p.name.replace(/'/g,"\\'")}')">Add to Bag</button>
        `;
        g.appendChild(c);
      });
      msgs.appendChild(g);
      msgs.scrollTop = msgs.scrollHeight;
    }
    async function send(text) {
      addMsg(text, "user");
      const r = await fetch("/chat", { method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({session_id:sid, message:text}) });
      const data = await r.json();
      addMsg(data.reply || "", "bot");
      renderProducts(data.products || []);
      const qty = (data.cart || []).reduce((a,b)=>a+b.qty,0);
      document.getElementById("bag").textContent = `Bag (${qty})`;
    }
    function addBag(sku, name) { send(`Add ${name} (${sku}) to cart`); }
    document.getElementById("form").addEventListener("submit", e => {
      e.preventDefault();
      const inp = document.getElementById("inp");
      if (inp.value.trim()) { send(inp.value.trim()); inp.value = ""; }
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


@app.post("/chat")
async def chat_endpoint(req: ChatRequest):
    try:
        LAST_RESULTS[req.session_id] = []
        chat = get_chat(req.session_id)
        resp = chat.send_message(f"[session_id={req.session_id}] {req.message}")
        return {
            "reply": resp.text or "",
            "products": LAST_RESULTS.get(req.session_id, []),
            "cart": CARTS.get(req.session_id, []),
        }
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))