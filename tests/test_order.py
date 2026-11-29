"""Order guardrails. No browser and no network."""
from __future__ import annotations

import json

import pytest

from wolt_order_mcp.order import PAY_LABEL, OrderError, decide_pay, shekel_amount, totals_match
from wolt_order_mcp.session import exchange, refresh_from_cookies, save_refresh_token, unwrap_token


def test_unwraps_the_cookie_shapes():
    assert unwrap_token("%22abc%22") == "abc"
    assert unwrap_token(json.dumps({"refreshToken": "tok"})) == "tok"


def test_cookie_list_finds_the_refresh_token():
    token = refresh_from_cookies([
        {"name": "__wtoken", "value": "nope"},
        {"name": "__wrtoken", "value": "%22sess%22"},
    ])
    assert token == "sess"


def test_pay_only_when_the_page_total_matches():
    page = f'סל\nלתשלום ₪ 82.04\n{PAY_LABEL}'
    assert shekel_amount(page) == 82.04
    assert decide_pay(page, 82.04) == "pay"
    assert totals_match(82.04, 82.0)
    with pytest.raises(OrderError, match="not ordering"):
        decide_pay(page, 70)
    with pytest.raises(OrderError, match="not on the page"):
        decide_pay("לתשלום ₪ 82.04", 82.04)


def test_exchange_stores_the_rotated_token(tmp_path, monkeypatch):
    monkeypatch.setenv("WOLT_SESSION_PATH", str(tmp_path / "session.json"))

    def post(url, data):
        assert b"grant_type=refresh_token" in data
        return {"access_token": "access", "refresh_token": "next"}

    out = exchange("first", post=post)
    assert out["access_token"] == "access"
    assert json.loads((tmp_path / "session.json").read_text())["refresh_token"] == "next"
    assert oct((tmp_path / "session.json").stat().st_mode & 0o777) == "0o600"


def test_save_does_not_require_a_prior_file(tmp_path, monkeypatch):
    monkeypatch.setenv("WOLT_SESSION_PATH", str(tmp_path / "nested" / "session.json"))
    save_refresh_token("abc")
    assert (tmp_path / "nested" / "session.json").exists()
