"""Refresh-token session. The card stays in the Wolt account."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AUTH_URL = "https://authentication.wolt.com/v1/wauth2/access_token"


class WoltAuthError(Exception):
    pass


def session_path() -> Path:
    return Path(os.environ.get("WOLT_SESSION_PATH", str(Path.home() / ".wolt-order" / "session.json")))


def unwrap_token(value: str) -> str:
    """Peel the quoting Wolt puts on the __wrtoken cookie."""
    text = urllib.parse.unquote(value or "").strip()
    for _ in range(3):
        if len(text) >= 2 and text[0] == text[-1] == '"':
            text = text[1:-1]
            continue
        break
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            text = str(data.get("refreshToken") or data.get("refresh_token") or "")
    return text.strip()


def refresh_from_cookies(cookies: list[dict]) -> str:
    for cookie in cookies:
        if cookie.get("name") == "__wrtoken":
            token = unwrap_token(str(cookie.get("value") or ""))
            if token:
                return token
    raise WoltAuthError("login finished without a Wolt session")


def load_refresh_token() -> str:
    path = session_path()
    if not path.exists():
        raise WoltAuthError("not logged in")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WoltAuthError("session file is unreadable") from exc
    token = str(data.get("refresh_token") or "").strip()
    if not token:
        raise WoltAuthError("not logged in")
    return token


_TOKEN_RE = re.compile(r"[A-Za-z0-9_\-]{40,}")


def pasted_token(raw: str) -> str:
    """Pull a refresh token out of a cookie value or a console paste."""
    text = (raw or "").strip().strip("`")
    unwrapped = unwrap_token(text)
    if len(unwrapped) >= 40 and " " not in unwrapped and "\n" not in unwrapped:
        return unwrapped
    found = _TOKEN_RE.findall(text)
    if not found:
        raise WoltAuthError("that did not look like a Wolt session")
    return max(found, key=len)


def install_pasted_token(raw: str, post=None) -> dict:
    """Check the pasted session with Wolt, then store it. The token is not returned."""
    exchange(pasted_token(raw), post=post)
    return {"logged_in": True}


def save_refresh_token(token: str) -> None:
    path = session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"refresh_token": token}), encoding="utf-8")
    os.chmod(path, 0o600)


def exchange(refresh_token: str, post=None) -> dict:
    """Turn a refresh token into an access token. Persists a rotated refresh token."""
    body = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
    }).encode()

    def _post(url: str, data: bytes) -> dict:
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            raise WoltAuthError(f"Wolt login rejected the session ({exc.code})") from exc

    payload = (post or _post)(AUTH_URL, body)
    access = str(payload.get("access_token") or "")
    rotated = str(payload.get("refresh_token") or refresh_token)
    if not access:
        raise WoltAuthError("Wolt did not return a session")
    save_refresh_token(rotated)
    return {"access_token": access, "refresh_token": rotated}
