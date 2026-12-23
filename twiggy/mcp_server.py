import json
import os
from asyncio import to_thread
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Annotated
from urllib.parse import urljoin, urlsplit

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import Field
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route

from . import catalog, commerce
from .db import Session, settings
from .mcp_results import CartResult, MenuResult, OrderResult, PlacementResult, PreviewResult, SearchResult
from .profiles import Diet
from .security import identity

mcp = MCPServer("Twiggy Commerce")
principal = ContextVar("twiggy_mcp_user", default=None)
ShortText = Annotated[str, Field(min_length=1, max_length=100)]
Money = Annotated[int, Field(ge=1, le=1_000_000)]
Spice = Annotated[int, Field(ge=1, le=5)]
Rating = Annotated[float, Field(ge=0, le=5)]
Quantity = Annotated[int, Field(ge=1, le=99)]
EditableQuantity = Annotated[int, Field(ge=0, le=99)]
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CREATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
EDIT = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)
PLACE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)


def execute(user_id, operation, lock, args, kwargs):
    with Session.begin() as db:
        user = commerce.get_user(db, user_id, lock=lock)
        return operation(db, user, *args, **kwargs)


def tool_result(payload, *, is_error=False):
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structured_content=payload,
        is_error=is_error,
    )


def refusal(code, message):
    return tool_result({"error": code, "message": message}, is_error=True)


async def run(operation, *args, lock=False, **kwargs):
    try:
        return tool_result(await to_thread(execute, principal.get(), operation, lock, args, kwargs))
    except commerce.CommerceError as error:
        return refusal(error.code, str(error))


@mcp.tool(annotations=READ_ONLY)
async def search_restaurants(
    query: ShortText | None = None,
    restaurant_name: ShortText | None = None,
    city: ShortText | None = None,
    cuisine: ShortText | None = None,
    diet: Diet | None = None,
    exclude_allergens: Annotated[list[ShortText], Field(max_length=20)] | None = None,
    max_price: Money | None = None,
    min_price: Money | None = None,
    min_rating: Rating | None = None,
    min_restaurant_rating: Rating | None = None,
    min_spice: Spice | None = None,
    max_spice: Spice | None = None,
    max_eta: Annotated[int, Field(ge=1, le=180)] | None = None,
    limit: Annotated[int, Field(ge=1, le=20)] = 8,
) -> Annotated[CallToolResult, SearchResult]:
    """Find open restaurants with matching dishes in the delivery city. Query is a dish keyword or 'dessert'.
    Price limits apply per dish in INR, rating is per dish, and max_eta is in minutes.
    Saved diet, allergens and order limit always apply. Results include original dish IDs.
    If all matching dishes conflicted with allergens, excluded_allergens lists the conflicts."""
    return await run(
        catalog.search,
        query=query,
        restaurant_name=restaurant_name,
        city=city,
        cuisine=cuisine,
        diet=diet,
        exclude_allergens=exclude_allergens or [],
        max_price=max_price,
        min_price=min_price,
        min_rating=min_rating,
        min_restaurant_rating=min_restaurant_rating,
        min_spice=min_spice,
        max_spice=max_spice,
        max_eta=max_eta,
        limit=limit,
    )


@mcp.tool(annotations=READ_ONLY)
async def get_menu(restaurant_id: ShortText) -> Annotated[CallToolResult, MenuResult]:
    """Get a restaurant's diet- and allergen-filtered menu, live availability and delivery times."""
    result = await run(catalog.menu, restaurant_id)
    if result.structured_content is None:
        return refusal("restaurant_not_found", "Restaurant not found in your city.")
    return result


@mcp.tool(annotations=CREATE)
async def add_to_cart(dish_id: ShortText, quantity: Quantity = 1) -> Annotated[CallToolResult, CartResult]:
    """Add the given quantity to the dish's existing quantity. The cart holds dishes from one restaurant."""
    return await run(commerce.update, dish_id, quantity, increment=True, lock=True)


@mcp.tool(name="get_cart", annotations=READ_ONLY)
@mcp.tool(annotations=READ_ONLY)
async def view_cart() -> Annotated[CallToolResult, CartResult]:
    """Get the active cart, total, delivery estimate, saved budget, and stated order limit."""
    return await run(commerce.cart, lock=True)


@mcp.tool(annotations=EDIT)
async def update_cart(
    dish_id: ShortText | None = None,
    quantity: EditableQuantity | None = None,
    swap_dish_id: ShortText | None = None,
    clear: bool = False,
) -> Annotated[CallToolResult, CartResult]:
    """Set the absolute quantity of dish_id (zero removes it). For an atomic swap, put the old ID in
    dish_id and the replacement in swap_dish_id, with optional replacement quantity. Clear empties the cart."""
    if (clear and any(value is not None for value in (dish_id, quantity, swap_dish_id))) or (
        swap_dish_id and quantity == 0
    ):
        return refusal("invalid_edit", "Choose a clear, quantity edit, removal or swap.")
    return await run(commerce.update, dish_id, quantity, swap_dish_id=swap_dish_id, clear=clear, lock=True)


@mcp.tool(name="confirm_order", annotations=CREATE)
@mcp.tool(annotations=CREATE)
async def preview_order() -> Annotated[CallToolResult, PreviewResult]:
    """Quote the current cart. Display the items, total, ETA, any budget overage, and approval stage.
    The quote expires after five minutes. This tool never places an order."""
    return await run(commerce.preview, lock=True)


@mcp.tool(annotations=PLACE)
async def place_order(
    confirmation_id: ShortText,
    approved: bool = False,
    approve_budget_overage: bool = False,
) -> Annotated[CallToolResult, PlacementResult]:
    """Place an order only after a fresh explicit user approval of this exact preview.
    If the preview exceeds the saved budget, get approval of the overage and set approve_budget_overage.
    Above INR 2,000 the first approval returns a new stage-two preview. Display it and obtain a second
    fresh approval before calling again with its new confirmation_id. A retry of the final approval
    returns the existing order."""
    return await run(commerce.place, confirmation_id, approved, approve_budget_overage, lock=True)


@mcp.tool(annotations=READ_ONLY)
async def track_order(order_id: ShortText | None = None) -> Annotated[CallToolResult, OrderResult]:
    """Get status and timeline for one of your orders. Omit the ID to track your latest order."""
    return await run(commerce.track, order_id)


@mcp.tool(annotations=EDIT)
async def cancel_order(order_id: ShortText | None = None) -> Annotated[CallToolResult, OrderResult]:
    """Cancel one of your orders while PLACED or ACCEPTED. Omit the ID for your latest order."""
    return await run(commerce.cancel, order_id)


class BearerMCP:
    def __init__(self):
        self.app = mcp.streamable_http_app(
            stateless_http=True,
            json_response=True,
            max_request_body_size=64 * 1024,
            transport_security=TransportSecuritySettings(
                allowed_hosts=[
                    "localhost",
                    "localhost:*",
                    "127.0.0.1",
                    "127.0.0.1:*",
                    urlsplit(settings.mcp_url).netloc,
                    *(urlsplit(origin).netloc for origin in settings.browser_origins),
                ],
                allowed_origins=settings.browser_origins,
                # Vercel validates routing hosts for public and private ingress.
                validate_host=not settings.vercel_hosted,
            ),
        )

    async def __call__(self, scope, receive, send):
        header = Headers(scope=scope).get("authorization", "")
        scheme, _, token = header.partition(" ")
        user_id = await to_thread(identity, token, "mcp") if scheme.lower() == "bearer" else None
        if not user_id:
            response = JSONResponse(
                {"detail": "A valid Twiggy bearer token is required."},
                401,
                headers={
                    "WWW-Authenticate": 'Bearer realm="Twiggy"',
                    "Cache-Control": "no-store",
                },
            )
            await response(scope, receive, send)
            return
        context = principal.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            principal.reset(context)


mcp_endpoint = BearerMCP()


def mcp_routes():
    return [Route(path, mcp_endpoint) for path in ("/mcp", "/mcp/")]


def mcp_endpoint_url():
    if base := os.getenv("TWIGGY_MCP_SERVICE_URL"):
        return urljoin(base.rstrip("/") + "/", "mcp")
    if settings.vercel_hosted:
        raise RuntimeError("Vercel did not inject the Twiggy MCP service binding.")
    return settings.mcp_url


@asynccontextmanager
async def connect_mcp(token, *, mode="auto", url=None):
    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=15) as http,
        Client(
            streamable_http_client(url or mcp_endpoint_url(), http_client=http),
            mode=mode,
            read_timeout_seconds=15,
        ) as client,
    ):
        yield client
