"""Compare a grocery list across Wolt stores near the delivery point.

Search uses the same public endpoint the Wolt site calls. It does not log in
and it does not place an order. Prices are the listed item price. A per-kilo
line is one kilo. Delivery is the base fee plus the distance add-on from the
delivery point. The service fee comes from the store's own price bands.
"""
from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SEARCH_URL = "https://restaurant-api.wolt.com/v1/pages/search"
DYNAMIC_URL = "https://consumer-api.wolt.com/order-xp/web/v1/venue/slug/{slug}/dynamic/"
STATIC_URL = "https://consumer-api.wolt.com/order-xp/web/v1/pages/venue/slug/{slug}/static"

_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "App-Language": "he",
    "User-Agent": "Mozilla/5.0",
}


class WoltError(Exception):
    pass


def delivery_point() -> tuple[str, str]:
    lat = os.environ.get("WOLT_LAT", "").strip()
    lon = os.environ.get("WOLT_LON", "").strip()
    if not lat or not lon:
        raise WoltError("WOLT_LAT and WOLT_LON are not set")
    return lat, lon


def _request(method: str, url: str, body: dict | None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=_HEADERS, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        raise WoltError(f"Wolt answered {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise WoltError(f"Wolt is unreachable: {exc.reason}") from exc


def eta_high(text: str | None) -> int | None:
    nums = [int(n) for n in re.findall(r"\d+", text or "")]
    return max(nums) if nums else None


def _unit(item: dict) -> str:
    price_type = str(item.get("price_type") or "")
    unit_type = str(item.get("unit_price_type") or "")
    if "weight" in price_type or unit_type == "per-kg":
        return "per_kg"
    return "each"


def _items(payload: dict) -> list[dict]:
    found: list[dict] = []
    for section in payload.get("sections") or []:
        for row in section.get("items") or []:
            item = row.get("menu_item") or {}
            link = ((row.get("link") or {}).get("menu_item_details") or {})
            name = str(item.get("name") or link.get("name") or "").strip()
            venue_id = item.get("venue_id") or link.get("venue_id")
            if not name or not venue_id or item.get("is_available") is False:
                continue
            found.append({
                "item_id": str(item.get("id") or link.get("id") or ""),
                "name": name,
                "price_agorot": int(item.get("price") or link.get("price") or 0),
                "unit": _unit(item if item.get("price_type") else link),
                "eta": item.get("estimate_range") or link.get("estimate_range") or "",
                "eta_high": eta_high(item.get("estimate_range") or link.get("estimate_range")),
                "venue_id": str(venue_id),
                "venue_name": str(item.get("venue_name") or link.get("venue_name") or ""),
                "venue_slug": str(link.get("venue_slug") or ""),
                "product_line": str(link.get("product_line") or ""),
            })
    return found


def _stem(token: str) -> str:
    for suffix in ("ות", "ים", "ה"):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            return token[: -len(suffix)]
    return token


def _token_in(token: str, name: str) -> bool:
    if token in name:
        return True
    # "עגבניה" should hit "עגבניות" without also matching a two-letter word.
    stem = _stem(token)
    if len(stem) < 3:
        return False
    return any(len(word) >= 3 and (word.startswith(stem) or stem.startswith(_stem(word))) for word in re.split(r"\s+", name))


def _pick(query: str, rows: list[dict]) -> dict | None:
    """Closest name that contains every word, then the cheaper one."""
    tokens = [part for part in re.split(r"\s+", query.strip()) if part]
    if not tokens:
        return None
    hits = [row for row in rows if all(_token_in(token, row["name"]) for token in tokens)]
    if not hits:
        return None
    hits.sort(key=lambda row: (
        row["name"].count(","),
        len(row["name"]) - len(query.strip()),
        row["price_agorot"],
    ))
    return hits[0]


def _kind(categories: list[dict], product_line: str) -> str:
    slugs = " ".join(str(cat.get("link_slug") or cat.get("slug") or "") for cat in categories)
    names = " ".join(str(cat.get("name") or "") for cat in categories)
    if product_line == "pharmacy" or "pharmacy" in slugs:
        return "pharmacy"
    if "fruits-vegetables" in slugs or "פירות וירקות" in names:
        return "greengrocer"
    if any(token in slugs for token in ("supermarkets", "grocery")) or any(
        token in names for token in ("סופרמרקטים", "מכולת וסופר")
    ):
        return "supermarket"
    return product_line or "other"


def _meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _band(ranges: list[dict], amount: float) -> int:
    """Wolt's fee is a + b * amount, for the band that contains amount."""
    for band in ranges:
        lo = band.get("min") or 0
        hi = band.get("max") or 0
        if amount >= lo and (hi == 0 or amount < hi):
            return int(round((band.get("a") or 0) + (band.get("b") or 0) * amount))
    return 0


def _venue_facts(dynamic: dict, static: dict, slug: str, lat: str, lon: str, items_agorot: int) -> dict:
    raw = dynamic.get("venue_raw") or {}
    categories = (static.get("venue_raw") or {}).get("categories") or []
    if not isinstance(categories, list):
        categories = []
    product_line = str((dynamic.get("venue") or {}).get("product_line") or (static.get("venue_raw") or {}).get("product_line") or "")
    specs = raw.get("delivery_specs") or {}
    pricing = specs.get("delivery_pricing") or {}
    base = int(pricing.get("base_price") or 0)
    distance_fee = 0
    coords = (raw.get("location") or {}).get("coordinates") or []
    if len(coords) == 2 and lat and lon:
        distance = _meters(float(lat), float(lon), float(coords[1]), float(coords[0]))
        distance_fee = _band(pricing.get("distance_ranges") or [], distance)
    delivery = base + distance_fee
    service = _band(pricing.get("price_ranges") or [], items_agorot)
    minimum = dynamic.get("order_minimum")
    minimum_ils = (minimum / 100) if isinstance(minimum, (int, float)) else None
    primary = next((cat.get("name") for cat in categories if cat.get("primary")), None)
    return {
        "kind": _kind(categories, product_line),
        "category": primary,
        "delivery_ils": round(delivery / 100, 2),
        "service_ils": round(service / 100, 2),
        "minimum_ils": minimum_ils,
        "below_minimum": minimum_ils is not None and items_agorot < minimum_ils * 100,
        "url": f"https://wolt.com/he/isr/tel-aviv/venue/{slug}",
    }


def _line(query: str, row: dict) -> dict:
    return {
        "query": query,
        "name": row["name"],
        "price_ils": round(row["price_agorot"] / 100, 2),
        "unit": row["unit"],
        "eta": row["eta"],
    }


def compare_basket(
    products: list[str],
    *,
    max_minutes: int = 30,
    places: str = "both",
    lat: str | None = None,
    lon: str | None = None,
    fetch=_request,
) -> dict:
    """Find stores that carry every product, then the cheapest in each kind."""
    queries = [part.strip() for part in products if part and part.strip()]
    if not queries:
        raise WoltError("name at least one product")
    if len(queries) > 6:
        raise WoltError("up to 6 products in one comparison")
    if max_minutes < 10 or max_minutes > 120:
        raise WoltError("max_minutes must be between 10 and 120")
    if places not in {"both", "greengrocer", "supermarket", "any"}:
        raise WoltError("places must be both, greengrocer, supermarket, or any")
    if lat is None or lon is None:
        lat, lon = delivery_point()

    product_line = None if places == "any" else "grocery"

    def search(query: str) -> tuple[str, list[dict]]:
        body: dict = {"q": query, "target": "items", "lat": lat, "lon": lon}
        sections = [{"slug": "sort_by", "values": [{"slug": "delivery_estimate", "selected": True}]}]
        if product_line:
            sections.insert(0, {
                "slug": "product_line",
                "values": [{"slug": product_line, "selected": True}],
            })
        body["sorting_and_filtering_v2"] = {"sections": sections}
        return query, _items(fetch("POST", SEARCH_URL, body))

    with ThreadPoolExecutor(max_workers=min(6, len(queries))) as pool:
        found = dict(pool.map(search, queries))

    # venue_id -> {meta, picks by query}
    venues: dict[str, dict] = {}
    for query, rows in found.items():
        by_venue: dict[str, list[dict]] = {}
        for row in rows:
            if row["eta_high"] is None or row["eta_high"] > max_minutes:
                continue
            by_venue.setdefault(row["venue_id"], []).append(row)
        for venue_id, rows_here in by_venue.items():
            chosen = _pick(query, rows_here)
            if chosen is None:
                continue
            slot = venues.setdefault(venue_id, {
                "id": venue_id,
                "name": chosen["venue_name"],
                "slug": chosen["venue_slug"],
                "picks": {},
            })
            if not slot["slug"]:
                slot["slug"] = chosen["venue_slug"]
            slot["picks"][query] = chosen

    complete = [slot for slot in venues.values() if len(slot["picks"]) == len(queries) and slot["slug"]]

    def classify(slot: dict) -> dict:
        try:
            static = fetch("GET", STATIC_URL.format(slug=urllib.parse.quote(slot["slug"])), None)
            raw = static.get("venue_raw") or {}
            categories = raw.get("categories") or []
            slot["kind"] = _kind(categories if isinstance(categories, list) else [], str(raw.get("product_line") or ""))
            slot["category"] = next((cat.get("name") for cat in categories if isinstance(cat, dict) and cat.get("primary")), None)
        except WoltError:
            slot["kind"] = "other"
            slot["category"] = None
        return slot

    complete.sort(key=lambda slot: sum(row["price_agorot"] for row in slot["picks"].values()))
    complete = complete[:40]
    if complete:
        with ThreadPoolExecutor(max_workers=min(8, len(complete))) as pool:
            complete = list(pool.map(classify, complete))

    def load(slot: dict) -> dict:
        slug = urllib.parse.quote(slot["slug"])
        dynamic_url = DYNAMIC_URL.format(slug=slug) + "?" + urllib.parse.urlencode({"lat": lat, "lon": lon})
        lines = [_line(query, slot["picks"][query]) for query in queries]
        items_total = round(sum(line["price_ils"] for line in lines), 2)
        try:
            dynamic = fetch("GET", dynamic_url, None)
            facts = _venue_facts(dynamic, {}, slot["slug"], lat, lon, int(round(items_total * 100)))
        except WoltError:
            facts = {
                "kind": "other",
                "category": None,
                "delivery_ils": None,
                "service_ils": None,
                "minimum_ils": None,
                "below_minimum": False,
                "url": f"https://wolt.com/he/isr/tel-aviv/venue/{slot['slug']}",
            }
        delivery = facts["delivery_ils"]
        service = facts["service_ils"]
        total = None
        if delivery is not None and service is not None:
            total = round(items_total + delivery + service, 2)
        return {
            "name": slot["name"],
            "kind": slot.get("kind") or facts["kind"],
            "category": slot.get("category") or facts["category"],
            "eta": max((line["eta"] for line in lines), key=lambda text: eta_high(text) or 0),
            "items": lines,
            "items_total_ils": items_total,
            "delivery_ils": delivery,
            "service_ils": service,
            "minimum_ils": facts["minimum_ils"],
            "below_minimum": facts["below_minimum"],
            "total_ils": total,
            "url": facts["url"],
        }

    if places == "both":
        wanted = ["greengrocer", "supermarket"]
    elif places == "any":
        wanted = [kind for kind in ("greengrocer", "supermarket", "pharmacy", "other") if any(row.get("kind") == kind for row in complete)]
    else:
        wanted = [places]

    shortlist: list[dict] = []
    for kind in wanted:
        rows = [row for row in complete if row.get("kind") == kind]
        rows.sort(key=lambda row: sum(item["price_agorot"] for item in row["picks"].values()))
        shortlist.extend(rows[:6])

    loaded: list[dict] = []
    if shortlist:
        with ThreadPoolExecutor(max_workers=min(8, len(shortlist))) as pool:
            loaded = list(pool.map(load, shortlist))

    def _rank(rows: list[dict]) -> list[dict]:
        return sorted(rows, key=lambda row: (
            row.get("below_minimum") is True,
            row["total_ils"] is None,
            row["total_ils"] if row["total_ils"] is not None else row["items_total_ils"],
        ))

    groups = []
    for kind in wanted:
        rows = _rank([row for row in loaded if row["kind"] == kind])
        groups.append({
            "kind": kind,
            "cheapest": rows[0] if rows else None,
            "runners_up": rows[1:3],
        })
    if places == "both":
        for kind in ("pharmacy", "other"):
            rows = _rank([row for row in loaded if row["kind"] == kind])
            if rows:
                groups.append({"kind": kind, "cheapest": rows[0], "runners_up": rows[1:3]})

    partial = []
    if not loaded:
        ranked = sorted(venues.values(), key=lambda slot: len(slot["picks"]), reverse=True)[:3]
        for slot in ranked:
            partial.append({
                "name": slot["name"],
                "found": sorted(slot["picks"]),
                "missing": [query for query in queries if query not in slot["picks"]],
            })

    return {
        "products": queries,
        "max_minutes": max_minutes,
        "places": places,
        "note": (
            "per_kg means one kilo. delivery_ils is the base fee plus the distance "
            "add-on from home. service_ils is Wolt's fee for this basket. A store "
            "with below_minimum cannot be ordered until the basket reaches "
            "minimum_ils. Nothing was ordered."
        ),
        "groups": groups,
        "partial": partial,
    }
