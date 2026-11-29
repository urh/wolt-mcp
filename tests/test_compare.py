"""Wolt basket comparison, with the HTTP calls replaced by fixtures."""
from __future__ import annotations

from wolt_order_mcp.compare import compare_basket, eta_high

LAT, LON = "32.06", "34.77"


def _item(name, price, eta, venue_id, venue, slug, line="grocery"):
    return {
        "link": {"menu_item_details": {
            "name": name,
            "price": price,
            "price_type": "simple-price",
            "estimate_range": eta,
            "venue_id": venue_id,
            "venue_name": venue,
            "venue_slug": slug,
            "product_line": line,
        }},
        "menu_item": {
            "name": name,
            "price": price,
            "price_type": "simple-price",
            "estimate_range": eta,
            "venue_id": venue_id,
            "venue_name": venue,
            "is_available": True,
        },
    }


def _search(rows):
    return {"sections": [{"name": "items", "items": rows}]}


def _dynamic(base, minimum=5000):
    return {
        "order_minimum": minimum,
        "venue": {"product_line": "grocery"},
        "venue_raw": {
            "location": {"coordinates": [float(LON), float(LAT)]},
            "delivery_specs": {"delivery_pricing": {
                "base_price": base,
                "distance_ranges": [{"min": 0, "max": 1000, "a": 0, "b": 0}],
                "price_ranges": [
                    {"min": 0, "max": 5000, "a": 5100, "b": -1},
                    {"min": 5000, "max": 0, "a": 100, "b": 0},
                ],
            }},
        },
    }


def _static(link_slug, primary_name):
    return {"venue_raw": {"categories": [
        {"primary": True, "name": primary_name, "link_slug": link_slug},
    ]}}


def test_eta_high_uses_the_slow_end():
    assert eta_high("15-25") == 25
    assert eta_high("30") == 30
    assert eta_high("") is None


def test_basket_splits_greengrocer_and_supermarket_and_skips_slow_stores():
    pages = {
        "בננה": _search([
            _item("בננה ברד", 900, "15-25", "cafe", "קפה", "cafe"),
            _item("בננה", 1600, "15-25", "green", "פירות הארץ", "green"),
            _item("בננה", 1400, "20-30", "super", "am:pm", "super"),
            _item("בננה", 500, "40-50", "far", "רחוק", "far"),
        ]),
        "עגבניה": _search([
            _item("עגבניה, עגבניות, שרי, תמר, מגי, אשכול", 100, "15-25", "green", "פירות הארץ", "green"),
            _item("עגבניות", 800, "15-25", "green", "פירות הארץ", "green"),
            _item("עגבניה", 700, "20-30", "super", "am:pm", "super"),
            _item("עגבניה", 400, "40-50", "far", "רחוק", "far"),
        ]),
    }
    dynamic = {"green": _dynamic(1200), "super": _dynamic(800)}
    static = {
        "green": _static("category-fruits-vegetables", "פירות וירקות"),
        "super": _static("category-grocery:tel aviv", "מכולת וסופר"),
    }

    def fetch(method, url, body):
        if method == "POST":
            return pages[body["q"]]
        slug = url.split("/slug/")[1].split("/")[0]
        return static[slug] if url.endswith("/static") else dynamic[slug]

    result = compare_basket(
        ["בננה", "עגבניה"], max_minutes=30, places="both",
        lat=LAT, lon=LON, fetch=fetch,
    )
    green = result["groups"][0]
    market = result["groups"][1]
    assert green["kind"] == "greengrocer"
    assert green["cheapest"]["name"] == "פירות הארץ"
    assert green["cheapest"]["items"][0]["name"] == "בננה"
    assert green["cheapest"]["items"][1]["name"] == "עגבניות"
    assert green["cheapest"]["items_total_ils"] == 24.0
    assert green["cheapest"]["delivery_ils"] == 12.0
    assert green["cheapest"]["service_ils"] == 27.0
    assert green["cheapest"]["total_ils"] == 63.0
    assert green["cheapest"]["below_minimum"] is True
    assert market["cheapest"]["name"] == "am:pm"
    assert market["cheapest"]["total_ils"] == 59.0
    assert result["partial"] == []


def test_partial_when_no_store_has_every_product():
    pages = {
        "בננה": _search([_item("בננה", 1000, "10-20", "a", "א", "a")]),
        "מלפפון": _search([_item("מלפפון", 1000, "10-20", "b", "ב", "b")]),
    }

    def fetch(method, url, body):
        assert method == "POST"
        return pages[body["q"]]

    result = compare_basket(
        ["בננה", "מלפפון"], lat=LAT, lon=LON, fetch=fetch,
    )
    assert result["groups"][0]["cheapest"] is None
    assert {row["name"] for row in result["partial"]} == {"א", "ב"}
