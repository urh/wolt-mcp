"""MCP tools. Login once. Pay only after the exact total was confirmed."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from .compare import WoltError, compare_basket
from .order import OrderError
from .session import WoltAuthError, exchange, install_pasted_token, load_refresh_token

server: Server = Server("wolt")


def _text(payload: object) -> list[TextContent]:
    body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return [TextContent(type="text", text=body)]


def _browser_script() -> Path:
    return Path(__file__).with_name("browser.mjs")


def _run_browser(command: str) -> dict:
    script = _browser_script()
    env = os.environ.copy()
    env.setdefault("WOLT_BROWSER_STATE", str(Path(env.get("WOLT_SESSION_PATH", Path.home() / ".wolt-order" / "session.json")).with_name("browser-state.json")))
    try:
        proc = subprocess.run(
            ["node", str(script), command],
            capture_output=True,
            text=True,
            timeout=180,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise WoltAuthError(f"Wolt {command} timed out") from exc
    line = ""
    for candidate in (proc.stdout or "").splitlines():
        if candidate.startswith("{"):
            line = candidate
    if not line:
        detail = (proc.stderr or proc.stdout or "no output").strip().splitlines()
        raise WoltAuthError(detail[-1][:300] if detail else "browser failed")
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        raise WoltAuthError("browser returned junk") from exc
    if not payload.get("ok"):
        raise WoltAuthError(str(payload.get("error") or "browser failed"))
    return payload


def status() -> dict:
    token = load_refresh_token()
    exchange(token)
    return {"logged_in": True}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="wolt_basket",
            description=(
                "Find Wolt stores near home that sell every named product within "
                "max_minutes. places=both returns the cheapest greengrocer and the "
                "cheapest supermarket. Does not order."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "products": {"type": "array", "items": {"type": "string"}},
                    "max_minutes": {"type": "integer"},
                    "places": {"type": "string"},
                },
                "required": ["products"],
            },
        ),
        Tool(
            name="wolt_set_session",
            description=(
                "Save a Wolt refresh token the user copied from their own browser "
                "(__wrtoken). Do not ask for a Google password. The result never "
                "includes the token. Does not store a card."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "refresh_token": {
                        "type": "string",
                        "description": "The __wrtoken value, or the console snippet output.",
                    },
                },
                "required": ["refresh_token"],
            },
        ),
        Tool(
            name="wolt_status",
            description="Whether a Wolt session is saved. No card numbers.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="wolt_place_order",
            description=(
                "Pay the current Wolt checkout with the card already saved on the "
                "account. Refuses unless confirm_total_ils matches the total on the "
                "checkout page. Call this only after the user just agreed to that exact total."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "confirm_total_ils": {"type": "number"},
                    "checkout_url": {"type": "string"},
                },
                "required": ["confirm_total_ils"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        if name == "wolt_basket":
            products = arguments.get("products") or []
            if isinstance(products, str):
                products = [products]
            minutes = arguments.get("max_minutes")
            return _text(compare_basket(
                [str(item) for item in products],
                max_minutes=int(minutes) if minutes else 30,
                places=str(arguments.get("places") or "both"),
            ))
        if name == "wolt_set_session":
            return _text(install_pasted_token(str(arguments.get("refresh_token") or "")))
        if name == "wolt_status":
            return _text(status())
        if name == "wolt_place_order":
            os.environ["WOLT_CONFIRM_TOTAL"] = str(arguments.get("confirm_total_ils"))
            if arguments.get("checkout_url"):
                os.environ["WOLT_CHECKOUT_URL"] = str(arguments["checkout_url"])
            payload = _run_browser("pay")
            payload.pop("ok", None)
            return _text(payload)
        return _text(f"Unknown tool: {name}")
    except (WoltError, WoltAuthError, OrderError) as exc:
        return _text(f"Wolt: {exc}")
    except Exception as exc:  # noqa: BLE001
        return _text(f"Wolt failed: {type(exc).__name__}: {exc}")


async def _main() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
