import json
import os
import random
import re
import time
import urllib.parse
from typing import Optional

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

BASE_URL = "https://www.samsonite.in"

PRODUCT_LINKS_FILE = "product_links.txt"
POLICY_LINKS_FILE = "policy_links.txt"
CATALOG_FILE = "catalog.json"
SITE_INFO_FILE = "site_info.json"
ERRORS_FILE = "crawler_errors.log"

# Set to True to hide the browser window, False to watch it crawl live
HEADLESS = False
# Set to a number like 10 for a quick test, or None to crawl every product found
MAX_PRODUCTS: Optional[int] = None
# Rotate browser context every N products to avoid stale WAF cookies
ROTATE_CONTEXT_EVERY = 25

POLICY_KEYWORDS = (
    "shipping", "delivery", "return", "refund", "exchange", "warranty",
    "privacy", "terms", "condition", "faq", "contact", "care-and-cleaning",
    "store-locator", "corporate", "fake-website", "fraud", "about",
)

SKIP_KEYWORDS = (
    "login", "account", "cart", "wishlist", "search", "blog",
    "gift-guide", "bucket-list", "art-of-packing", "brand-story",
    "b2b", "upnaway", "membership", "best-bags",
)

NAV_KEYWORDS = (
    "new-arrival", "new-in", "best-seller", "luggage", "backpack",
    "bag", "duffle", "accessories", "personalisation", "for-her", "for-him",
)


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def clean_title(s: str) -> str:
    txt = clean_text(s)
    if "," in txt:
        txt = txt.split(",", 1)[0].strip()
    return txt


def clean_price(val) -> Optional[int]:
    if val is None:
        return None
    txt = str(val).replace(",", "").replace("₹", "").replace("INR", "").replace("Rs.", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)", txt)
    if not m:
        return None
    n = int(round(float(m.group(1))))
    return n if 100 <= n <= 500000 else None


def is_product_url(url: str) -> bool:
    low = url.lower()
    if "samsonite.in" not in low:
        return False
    if any(k in low for k in SKIP_KEYWORDS):
        return False
    return bool(re.search(r"/(?:ss-)?[a-z0-9]{2,8}-\d{3,6}\.html$", low))


def is_policy_url(url: str) -> bool:
    low = url.lower()
    if "samsonite.in" not in low or is_product_url(url):
        return False
    return any(k in low for k in POLICY_KEYWORDS)


def scroll_page(page, max_scrolls: int = 10):
    prev_h = 0
    for _ in range(max_scrolls):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1200)
        curr_h = page.evaluate("document.body.scrollHeight")
        if curr_h == prev_h:
            break
        prev_h = curr_h


def collect_links_from_soup(soup: BeautifulSoup, product_urls: set, policy_urls: set, category_urls: set):
    for a in soup.find_all("a", href=True):
        full = urllib.parse.urljoin(BASE_URL, a["href"].split("#")[0].split("?")[0])
        if "samsonite.in" not in full.lower():
            continue
        if is_product_url(full):
            product_urls.add(full)
        elif is_policy_url(full):
            policy_urls.add(full)
        elif any(k in full.lower() for k in NAV_KEYWORDS) and not any(s in full.lower() for s in SKIP_KEYWORDS):
            category_urls.add(full)


def extract_json_ld_product(soup: BeautifulSoup) -> dict:
    for tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = (tag.string or tag.get_text() or "").strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        candidates = data if isinstance(data, list) else [data]
        for obj in candidates:
            if isinstance(obj, dict) and obj.get("@type") == "Product":
                return obj
            if isinstance(obj, dict) and isinstance(obj.get("@graph"), list):
                for node in obj["@graph"]:
                    if isinstance(node, dict) and node.get("@type") == "Product":
                        return node
    return {}


def parse_product_page(url: str, html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    ld = extract_json_ld_product(soup)
    pdp = soup.select_one(".product-detail, .pdp-main, main") or soup

    # Specifications table (SKU, Colour, Dimension, Volume, Weight, Warranty, Origin, Importer)
    specs = {}
    for row in pdp.select("table tr, .product-attributes li, .spec-row"):
        cells = row.find_all(["th", "td", "span", "strong"])
        if len(cells) >= 2:
            k = clean_text(cells[0].get_text()).rstrip(":").lower()
            v = clean_text(cells[1].get_text())
            if k and v:
                specs[k] = v

    sku = specs.get("sku") or clean_text(str(ld.get("sku") or ""))
    if not sku:
        m_sku = re.search(r"((?:ss-)?[a-z0-9]{2,8}-\d{3,6})\.html$", url, re.I)
        sku = m_sku.group(1) if m_sku else url.rstrip("/").split("/")[-1].replace(".html", "")

    # Brand line, Collection, Variant
    brand_el = pdp.select_one(".product-brand, .brand-name, [itemprop='brand']")
    brand_line = clean_text(brand_el.get_text()) if brand_el else "Samsonite"

    h1 = pdp.find("h1")
    h1_text = clean_title(h1.get_text()) if h1 else ""
    collection = h1_text or clean_title(str(ld.get("name") or ""))
    if not collection:
        m_col = re.search(r"/samsonite/[^/]+/([^/]+)/ss-", url, re.I)
        collection = m_col.group(1).replace("-", " ").upper() if m_col else "SAMSONITE"

    sub_el = pdp.select_one(".product-subtitle, .product-type, .product-name-sub, h2")
    variant = clean_title(sub_el.get_text()) if sub_el else ""

    # Price & MRP strictly scoped to main PDP container
    price_el = pdp.select_one(".prices .sales .value, .price-item--sale, [itemprop='price']")
    mrp_el = pdp.select_one(".prices .strike-through .value, .price-item--regular")
    price_inr = clean_price(price_el.get("content") or price_el.get_text()) if price_el else None
    mrp_inr = clean_price(mrp_el.get_text()) if mrp_el else price_inr
    if price_inr is None and isinstance(ld.get("offers"), dict):
        price_inr = clean_price(ld["offers"].get("price"))
        mrp_inr = clean_price(ld["offers"].get("highPrice")) or price_inr
    if price_inr and not mrp_inr:
        mrp_inr = price_inr

    discount_pct = round(((mrp_inr - price_inr) / mrp_inr) * 100) if (mrp_inr and price_inr and mrp_inr > price_inr) else 0
    in_stock = "out of stock" not in pdp.get_text(" ", strip=True).lower()[:2500]

    # Colours & Sizes (ignore numeric codes like 2724)
    colors = []
    for el in pdp.select(".color-attribute, .swatch-value, button[aria-label*='color' i]"):
        val = clean_text(el.get("title") or el.get("aria-label") or "")
        if val and not re.search(r"^\d+$|cm$", val, re.I) and val not in colors:
            colors.append(val)
    if specs.get("colour") and specs["colour"] not in colors:
        colors.insert(0, specs["colour"])

    sizes = []
    for el in pdp.select(".size-attribute, [data-attr='size'] button, .select-size option"):
        val = clean_text(el.get_text())
        if val and val.lower() not in ("select size", "size") and val not in sizes:
            sizes.append(val)

    # Images (main + gallery)
    gallery = []
    ld_img = ld.get("image")
    if isinstance(ld_img, list):
        for img_url in ld_img:
            if str(img_url).startswith("http") and img_url not in gallery:
                gallery.append(str(img_url).strip())
    elif isinstance(ld_img, str) and ld_img.startswith("http"):
        gallery.append(ld_img.strip())

    og_img = soup.find("meta", attrs={"property": "og:image"})
    if og_img and og_img.get("content"):
        u_img = urllib.parse.urljoin(BASE_URL, og_img["content"].strip())
        if u_img not in gallery:
            gallery.append(u_img)

    for img in pdp.select(".product-gallery img, .primary-images img, .carousel-item img"):
        src = img.get("src") or img.get("data-src") or ""
        if src.startswith("http") and src not in gallery:
            gallery.append(src)

    # Category & Personalisation
    blob = f"{url} {collection} {variant}".lower()
    if any(k in blob for k in ("backpack", "laptop")):
        category = "backpack"
    elif any(k in blob for k in ("duffle", "tote", "crossbody", "bag")):
        category = "duffle"
    elif any(k in blob for k in ("cube", "sleeve", "tag", "cover", "pillow", "accessor")):
        category = "accessories"
    else:
        category = "luggage"

    personalisation = bool(re.search(r"personalise\s+this\s+product|free\s+personalisation", pdp.get_text(" ", strip=True), re.I))

    return {
        "sku": sku,
        "sku_official": sku,
        "brand_line": brand_line,
        "collection": collection.upper(),
        "name": variant or collection,
        "category": category,
        "price_inr": price_inr,
        "mrp_inr": mrp_inr,
        "discount_pct": discount_pct,
        "in_stock": in_stock,
        "color": colors[0] if colors else specs.get("colour", ""),
        "colors_available": colors[:8],
        "sizes_available": sizes[:6],
        "dimension": specs.get("dimension", specs.get("dimensions", "")),
        "volume": specs.get("volume", ""),
        "weight": specs.get("weight", ""),
        "warranty": specs.get("warranty", ""),
        "country_of_origin": specs.get("country of origin", ""),
        "importer_details": specs.get("importer/manufacturer details", ""),
        "personalisation_available": personalisation,
        "specs": specs,
        "image": gallery[0] if gallery else "",
        "images": gallery[:8],
        "url": url,
    }


def new_context_page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    return context, page


def goto_with_retry(page, url: str, retries: int = 2):
    last_exc = None
    for attempt in range(retries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_selector("h1", timeout=8000)
            except Exception:
                pass
            page.wait_for_timeout(2000)
            return
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                time.sleep(random.uniform(5.0, 9.0))
                try:
                    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1500)
                except Exception:
                    pass
    raise last_exc


def main():
    product_urls = set()
    policy_urls = set()
    category_urls = set()
    catalog = []
    policies = {}
    errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=HEADLESS,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context, page = new_context_page(browser)

        # 1. Homepage
        print("1. Opening homepage...")
        page.goto(BASE_URL, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        scroll_page(page, max_scrolls=5)
        collect_links_from_soup(BeautifulSoup(page.content(), "lxml"), product_urls, policy_urls, category_urls)
        print(f"   Found {len(category_urls)} categories, {len(policy_urls)} policies, {len(product_urls)} products on homepage.")

        # 2. Scan all category pages
        for i, cat_url in enumerate(sorted(category_urls), start=1):
            try:
                print(f"2. [{i}/{len(category_urls)}] Scanning category: {cat_url}")
                page.goto(cat_url, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(1800)
                scroll_page(page, max_scrolls=12)
                collect_links_from_soup(BeautifulSoup(page.content(), "lxml"), product_urls, policy_urls, set())
            except Exception as exc:
                errors.append(f"CATEGORY {cat_url} -> {exc}")

        sorted_products = sorted(product_urls)
        sorted_policies = sorted(policy_urls)

        with open(PRODUCT_LINKS_FILE, "w", encoding="utf-8") as f:
            for u in sorted_products:
                f.write(u + "\n")
        with open(POLICY_LINKS_FILE, "w", encoding="utf-8") as f:
            for u in sorted_policies:
                f.write(u + "\n")

        print(f"\nSaved {len(sorted_products)} product links -> {PRODUCT_LINKS_FILE}")
        print(f"Saved {len(sorted_policies)} policy links -> {POLICY_LINKS_FILE}\n")

        # 3. Crawl every product page (resuming from existing catalog.json if present)
        done_urls = set()
        if os.path.exists(CATALOG_FILE):
            try:
                existing = json.load(open(CATALOG_FILE, encoding="utf-8"))
                if isinstance(existing, list):
                    catalog.extend(existing)
                    done_urls = {x.get("url") for x in existing if x.get("url")}
            except Exception:
                pass

        targets = [u for u in sorted_products if u not in done_urls]
        if MAX_PRODUCTS:
            targets = targets[:MAX_PRODUCTS]

        for idx, url in enumerate(targets, start=1):
            if idx > 1 and (idx - 1) % ROTATE_CONTEXT_EVERY == 0:
                try:
                    context.close()
                except Exception:
                    pass
                context, page = new_context_page(browser)
                try:
                    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
                    page.wait_for_timeout(1500)
                except Exception:
                    pass

            try:
                goto_with_retry(page, url, retries=2)
                try:
                    spec_tab = page.locator("text=/^SPECIFICATIONS$/i").first
                    if spec_tab.count() > 0:
                        spec_tab.click(timeout=3000)
                        page.wait_for_timeout(600)
                except Exception:
                    pass

                item = parse_product_page(url, page.content())
                catalog.append(item)
                print(f"3. [{idx}/{len(targets)}] OK: {item['sku']} | {item['collection']} | {item['price_inr']} | img={'yes' if item['image'] else 'no'}")
            except Exception as exc:
                err = f"PRODUCT {url} -> {exc}"
                errors.append(err)
                print(f"3. [{idx}/{len(targets)}] FAIL: {err}")

            if idx % 10 == 0:
                with open(CATALOG_FILE, "w", encoding="utf-8") as f:
                    json.dump(catalog, f, indent=2, ensure_ascii=False)

            time.sleep(random.uniform(2.5, 5.5))

        # 4. Crawl policy & T&C pages
        for idx, url in enumerate(sorted_policies, start=1):
            try:
                goto_with_retry(page, url, retries=1)
                psoup = BeautifulSoup(page.content(), "lxml")
                main_el = psoup.select_one("main, .content-asset, .page-content") or psoup.body
                text = clean_text(main_el.get_text(" ", strip=True)) if main_el else ""
                if text:
                    policies[url] = text[:5000]
                print(f"4. [{idx}/{len(sorted_policies)}] POLICY OK: {url}")
            except Exception as exc:
                errors.append(f"POLICY {url} -> {exc}")

        try:
            context.close()
        except Exception:
            pass
        browser.close()

    with open(CATALOG_FILE, "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2, ensure_ascii=False)
    with open(SITE_INFO_FILE, "w", encoding="utf-8") as f:
        json.dump({"official_website": BASE_URL, "policies": policies}, f, indent=2, ensure_ascii=False)
    with open(ERRORS_FILE, "w", encoding="utf-8") as f:
        for e in errors:
            f.write(e + "\n")

    print(f"\nDONE! Saved {len(catalog)} products -> {CATALOG_FILE}, {len(policies)} policies -> {SITE_INFO_FILE}, {len(errors)} errors -> {ERRORS_FILE}")


if __name__ == "__main__":
    main()