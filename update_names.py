import json
import re
from urllib.parse import urlparse

OVERRIDES = {
    "ss-164694-2724": "New Streamlite SP55/20 FR Harry Potter",
    "ss-164693-1451": "Toiis L SP68/25 EXP Harry Potter",
    "ss-164699-1451": "Toiis TA LPT SLV 14.1 Harry Potter",
    "XA80001-1408": "Tenet Sam Red Backpack",
    "XA60001-1633": "Atelier Sam Red Backpack",
    "XA90001-1408": "Urbane Sam Red Backpack",
}

SKIP_SLUGS = {
    "samsonite",
    "samsonite-red",
    "samsonite-black-label",
    "samsonite-x-batman",
}

UPPER_TOKENS = {
    "SP55/20", "SP68/25", "SP69/25", "SP75/28", "SP76/28", "SP79/29", "SP81/30", "SP82/31",
    "FR", "EXP", "TAG", "FT", "LPT", "SLV", "WH", "MGN", "BLK", "TSA", "DLX", "HS", "BT", "TA", "XP",
}


def format_word(word: str) -> str:
    cleaned = word.strip()
    if not cleaned:
        return ""
    if cleaned.upper() in UPPER_TOKENS or re.fullmatch(r"SP\d+(/\d+)?", cleaned, flags=re.I):
        return cleaned.upper()
    return cleaned.capitalize()


def extract_collection(url: str) -> str:
    parts = [s for s in urlparse(url or "").path.strip("/").split("/") if s]
    for seg in reversed(parts[:-1]):
        low = seg.lower()
        if low not in SKIP_SLUGS and not re.fullmatch(r"sp\d+.*", low):
            return re.sub(r"^sbl[- ]", "", seg.replace("-", " "), flags=re.I).strip()
    return ""


def main() -> None:
    path = "catalog.json"
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    for item in data:
        sku = str(item.get("sku") or "").strip()
        raw_colors = item.get("colors") or []
        cm_sizes = [c for c in raw_colors if "cm" in str(c).lower()]
        colors = [c for c in raw_colors if "cm" not in str(c).lower()]

        if cm_sizes and item.get("size_cm") in (None, "", "See product page"):
            item["size_cm"] = ", ".join(cm_sizes)
        item["colors"] = colors or ["Multiple Colors"]

        if sku in OVERRIDES:
            full_name = OVERRIDES[sku]
        else:
            col = extract_collection(item.get("url", ""))
            raw_name = re.sub(
                r"^(SAMSONITE BLACK LABEL|SAMSONITE RED|SAMSONITE X BATMAN|SAMSONITE)\s+",
                "",
                str(item.get("name") or "").strip(),
                flags=re.I,
            ).strip()
            combined = (
                f"{col} {raw_name}".strip()
                if col and col.lower() not in raw_name.lower()
                else (raw_name or sku)
            )
            full_name = " ".join(format_word(w) for w in combined.split())

        item["name"] = full_name
        item["display_name"] = full_name
        if not item.get("collection"):
            item["collection"] = extract_collection(item.get("url", "")).lower()

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Updated {len(data)} products in {path}")


if __name__ == "__main__":
    main()