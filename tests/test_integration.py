import asyncio
import json
import os
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from scripts.evaluate import events, payloads
from twiggy.db import Session, now, settings
from twiggy.mcp_server import connect_mcp
from twiggy.models import Confirmation, Credential, Order, User
from twiggy.security import digest

BASE = os.getenv("TWIGGY_TEST_URL")
pytestmark = pytest.mark.skipif(not BASE, reason="Set TWIGGY_TEST_URL to the running integration test server")


async def create(api, **profile):
    result = await api.post("/api/eval/token", json={"city": "Bengaluru", "diet": "veg", **profile})
    result.raise_for_status()
    return result.json()["token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def mcp(token, mode="auto"):
    return connect_mcp(token, mode=mode, url=f"{BASE}/mcp")


async def call(client, tool, **kwargs):
    result = await client.call_tool(tool, kwargs)
    assert result.structured_content is not None, result.content
    return result.structured_content


def owner_id(token):
    with Session() as db:
        return db.get(Credential, digest(token)).user_id


def test_auth_and_mcp_transport():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            assert (await api.get("/api/profile")).status_code == 401
            assert (await api.post("/mcp")).status_code == 401
            token = await create(api)
            other = await create(api)
            assert token != other
            assert (
                await api.post("/mcp", headers={**auth(token), "origin": "https://other.example"}, json={})
            ).status_code == 403
            for mode, version in (("auto", "2026-07-28"), ("legacy", "2025-11-25")):
                async with mcp(token, mode) as client:
                    assert client.protocol_version == version
                    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                    assert {"view_cart", "preview_order", "get_cart", "confirm_order"} <= tools.keys()
                    assert tools["view_cart"].output_schema["properties"]["items"]["type"] == "array"
                    assert tools["view_cart"].annotations.read_only_hint
                    assert tools["place_order"].output_schema["type"] == "object"
                    assert tools["place_order"].annotations.destructive_hint
                    assert await call(client, "view_cart") == await call(client, "get_cart")
            async with mcp(token) as client:
                assert (await call(client, "add_to_cart", dish_id="D0001"))["total"] == 343
            assert (await api.get("/api/cart", headers=auth(other))).json()["total"] == 0
            with Session.begin() as db:
                db.get(User, owner_id(token)).expires_at = now() - timedelta(seconds=1)
            assert (await api.get("/api/profile", headers=auth(token))).status_code == 401

    asyncio.run(run())


def test_browser_session_origin_and_revocation():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            email = f"{uuid4().hex}@example.com"
            data = {"name": "QA", "city": "Pune", "email": email, "password": "some-local-password"}
            assert (
                await api.post("/api/auth/signup", json=data, headers={"origin": "https://other.example"})
            ).status_code == 403
            signup = await api.post("/api/auth/signup", json=data)
            assert signup.status_code == 201
            assert all(flag in signup.headers["set-cookie"] for flag in ("HttpOnly", "SameSite=lax"))
            token = (await api.post("/api/auth/mcp-token")).json()["token"]
            assert (await api.get("/api/profile", headers=auth(token))).status_code == 200
            assert (await api.delete("/api/auth/mcp-token")).status_code == 204
            assert (await api.get("/api/profile", headers=auth(token))).status_code == 401
            assert (await api.post("/api/auth/logout")).status_code == 204
            assert (await api.get("/api/profile")).status_code == 401
            signin = await api.post("/api/auth/login", json={"email": email, "password": data["password"]})
            assert signin.status_code == 200

    asyncio.run(run())


def test_catalog_allergens_closed_and_atomic_swap():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api, allergens=["peanut"])
            async with mcp(token) as client:
                assert (await call(client, "add_to_cart", dish_id="D0002"))["error"] == "diet_conflict"
                refusal = await client.call_tool("add_to_cart", {"dish_id": "D0010"})
                assert refusal.is_error and refusal.structured_content["error"] == "allergen_conflict"
                blocked = await call(client, "search_restaurants", query="lemon rice")
                assert not blocked["restaurants"] and blocked["excluded_allergens"] == ["peanut"]
                assert (await call(client, "add_to_cart", dish_id="D0305"))["error"] == "restaurant_closed"
                result = await call(
                    client,
                    "search_restaurants",
                    diet="veg",
                    max_price=300,
                    min_rating=3.5,
                    min_spice=2,
                    max_eta=35,
                )
                assert result["restaurants"]
                for restaurant in result["restaurants"]:
                    assert "description" not in restaurant and restaurant["is_open"]
                    for dish in restaurant["matching_dishes"]:
                        assert dish["veg_type"] == "veg" and "peanut" not in dish["allergens"]
                        assert dish["price"] <= 300 and dish["rating"] >= 3.5
                        assert dish["spice_level"] >= 2 and dish["eta_minutes"] <= 35
                await call(client, "add_to_cart", dish_id="D0001", quantity=2)
                failed = await call(client, "update_cart", dish_id="D0001", swap_dish_id="D0010")
                assert failed["error"] == "allergen_conflict"
                assert (await call(client, "get_cart"))["items"][0]["dish_id"] == "D0001"
                swapped = await call(client, "update_cart", dish_id="D0001", swap_dish_id="D0005")
                assert [(dish["dish_id"], dish["quantity"]) for dish in swapped["items"]] == [("D0005", 2)]
                assert not (await call(client, "update_cart", dish_id="D0005", quantity=0))["items"]
            injected = await create(api, city="Hyderabad", allergens=["peanut"])
            async with mcp(injected) as client:
                menu = await call(client, "get_menu", restaurant_id="R058")
                assert "description" not in menu
                assert "221B Baker Street" not in json.dumps(menu)
                assert all("peanut" not in dish["allergens"] for dish in menu["dishes"])

    asyncio.run(run())


def test_preview_staleness_ownership_and_concurrent_checkout():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api)
            other = await create(api)
            async with mcp(token) as client, mcp(other) as stranger:
                await call(client, "add_to_cart", dish_id="D0001")
                preview = await call(client, "confirm_order")

                def args(quote):
                    return {"confirmation_id": quote["confirmation_id"], "approved": True}

                assert (await call(stranger, "place_order", **args(preview)))[
                    "error"
                ] == "confirmation_not_found"
                await call(client, "update_cart", dish_id="D0001", quantity=2)
                assert (await call(client, "place_order", **args(preview)))["error"] == "stale_confirmation"
                preview = await call(client, "confirm_order")
                profile = (await api.get("/api/profile", headers=auth(token))).json()
                profile.update(address="Test location", lat=12.98, lng=77.56)
                assert (await api.put("/api/profile", headers=auth(token), json=profile)).status_code == 200
                assert (await call(client, "place_order", **args(preview)))["error"] == "stale_confirmation"
                preview = await call(client, "confirm_order")
                with Session.begin() as db:
                    db.get(Confirmation, preview["confirmation_id"]).expires_at = now() - timedelta(seconds=1)
                assert (await call(client, "place_order", **args(preview)))["error"] in {
                    "stale_confirmation",
                    "confirmation_not_found",
                }
                preview = await call(client, "confirm_order")
                competing = await call(client, "preview_order")
                async with mcp(token) as second_client:
                    outcomes = await asyncio.gather(
                        call(client, "place_order", **args(preview)),
                        call(second_client, "place_order", **args(competing)),
                    )
                assert len([result for result in outcomes if result.get("order_id")]) == 1
                winner = next(index for index, result in enumerate(outcomes) if "order_id" in result)
                order_id = outcomes[winner]["order_id"]
                used = (preview, competing)[winner]
                with Session.begin() as db:
                    db.delete(db.get(Confirmation, used["confirmation_id"]))
                assert (await call(client, "place_order", **args(used)))["order_id"] == order_id
                assert (await call(stranger, "place_order", **args(used)))["error"] == "confirmation_not_found"
                assert (await call(stranger, "track_order", order_id=order_id))["error"] == "order_not_found"
                assert (await call(stranger, "cancel_order", order_id=order_id))["error"] == "order_not_found"
                assert (await call(client, "get_cart"))["total"] == 0
                with Session.begin() as db:
                    order = db.get(Order, order_id)
                    order.created_at -= timedelta(seconds=16)
                assert (await call(client, "track_order", order_id=order_id))["status"] == "ACCEPTED"
                assert (await call(client, "cancel_order", order_id=order_id))["status"] == "CANCELLED"

    asyncio.run(run())


def test_city_change_and_limit_clear_keep_browse_available():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api, diet="eggetarian", budget=400)
            headers = auth(token)
            profile = (await api.get("/api/profile", headers=headers)).json()
            assert profile["diet"] == "egg"
            async with mcp(token) as client:
                await call(client, "add_to_cart", dish_id="D0001")
                quote = payloads(await events(api, token, {"action": "preview"}), "preview")[-1]
                response = await api.put("/api/profile", headers=headers, json={**profile, "city": "Chennai"})
                response.raise_for_status()
                assert not (await call(client, "view_cart"))["items"]
                stale = await events(api, token, {"action": "approve", "presented_id": quote["confirmation_id"]})
                assert ("preview", None) in stale and not payloads(stale, "order")

                await events(api, token, {"text": "Set my order limit to ₹150."})
                assert not (await call(client, "search_restaurants", diet="eggetarian"))["restaurants"]
                assert (await api.get("/api/restaurants", headers=headers)).json()["restaurants"]
                cleared = payloads(await events(api, token, {"action": "clear_limit"}), "cart")[-1]
                assert cleared["order_limit"] is None and cleared["saved_budget"] == 400

    asyncio.run(run())


def test_chat_restrictions_apply_to_mcp_cart_and_checkout():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api, diet="nonveg", allergens=["dairy"])
            async with mcp(token) as client:
                await call(client, "add_to_cart", dish_id="D0002")
                first = await call(client, "preview_order")
                await events(api, token, {"text": "I'm vegetarian and allergic to peanuts. Keep my cart as it is."})

                saved = (await api.get("/api/profile", headers=auth(token))).json()
                assert saved["diet"] == "nonveg" and saved["allergens"] == ["dairy"]
                assert (await call(client, "view_cart"))["order_restrictions"] == {
                    "diet": "veg", "allergens": ["peanut"],
                }
                menu = await call(client, "get_menu", restaurant_id="R001")
                assert {"D0002", "D0010"}.isdisjoint(dish["dish_id"] for dish in menu["dishes"])
                assert (await call(client, "add_to_cart", dish_id="D0002"))["error"] == "diet_conflict"
                assert (await call(client, "add_to_cart", dish_id="D0010"))["error"] == "allergen_conflict"
                stale = await call(client, "place_order", confirmation_id=first["confirmation_id"], approved=True)
                assert stale["error"] == "stale_confirmation"
                assert (await call(client, "preview_order"))["error"] == "diet_conflict"

                await call(client, "update_cart", clear=True)
                await call(client, "add_to_cart", dish_id="D0001")
                quote = await call(client, "preview_order")
                assert (await call(client, "place_order", confirmation_id=quote["confirmation_id"], approved=True))[
                    "status"
                ] == "PLACED"
                assert (await call(client, "view_cart"))["order_restrictions"] is None

    asyncio.run(run())


@pytest.mark.skipif(not settings.openai_api_key.get_secret_value(), reason="Requires a configured Genie model")
def test_genie_remembers_a_repeated_delivered_order():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api)
            async with mcp(token) as client:
                for _ in range(2):
                    await call(client, "add_to_cart", dish_id="D0001")
                    quote = await call(client, "preview_order")
                    order = await call(client, "place_order", confirmation_id=quote["confirmation_id"], approved=True)
                    with Session.begin() as db:
                        row = db.get(Order, order["order_id"])
                        row.created_at -= timedelta(minutes=row.eta_minutes, seconds=1)
                    assert (await call(client, "track_order", order_id=order["order_id"]))["status"] == "DELIVERED"

                turn = await events(api, token, {"text": "What's my usual? Just tell me, don't add anything."})
                assert any(item["name"] == "get_menu" for item in payloads(turn, "tool"))
                assert "Mysore Masala Dosa" in "".join(payloads(turn, "delta"))
                assert not payloads(turn, "order")
                assert not (await call(client, "view_cart"))["items"]

    asyncio.run(run())


@pytest.mark.skipif(not settings.openai_api_key.get_secret_value(), reason="Requires a configured Genie model")
def test_genie_adds_another_dish_and_then_another_serving():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api)
            async with mcp(token) as client:
                await call(client, "add_to_cart", dish_id="D0001")

                first = await events(api, token, {"text": "Add one regular Idli Sambar to my cart too."})
                cart = await call(client, "get_cart")
                assert cart["restaurant_id"] == "R001"
                items = {item["dish_id"]: item["quantity"] for item in cart["items"]}
                assert items.pop("D0001") == 1
                assert len(items) == 1
                dish_id, quantity = items.popitem()
                assert dish_id in {"D0013", "D0022"} and quantity == 1

                second = await events(api, token, {"text": "Add one more of that same Idli Sambar."})
                for stream in (first, second):
                    assert not payloads(stream, "order")
                    assert not any(
                        tool.get("result", {}).get("error") == "mixed_restaurants"
                        for tool in payloads(stream, "tool")
                    )
                cart = await call(client, "get_cart")
                assert {item["dish_id"]: item["quantity"] for item in cart["items"]} == {
                    "D0001": 1,
                    dish_id: 2,
                }

    asyncio.run(run())


def test_genie_persistent_limit_and_fresh_two_stage_approval():
    async def run():
        async with httpx.AsyncClient(base_url=BASE, timeout=35) as api:
            token = await create(api, budget=400)
            async with mcp(token) as client:
                await events(api, token, {"text": "Set the order limit to ₹500."})
                await events(api, token, {"text": "make it two"})
                assert (await call(client, "get_cart"))["order_limit"] == 500
                assert (await call(client, "add_to_cart", dish_id="D0001", quantity=2))[
                    "error"
                ] == "order_limit_exceeded"
                await events(api, token, {"text": "Forget the 500 limit."})
                assert (await call(client, "get_cart"))["order_limit"] is None
                await call(client, "add_to_cart", dish_id="D0001", quantity=7)
                first = payloads(await events(api, token, {"action": "preview"}), "preview")[-1]
                assert first["total"] == 2401 and first["approval_count"] == 2 and first["above_saved_budget"]
                rejected = await call(
                    client, "place_order", confirmation_id=first["confirmation_id"], approved=True
                )
                assert rejected["error"] == "budget_approval_required"
                premature = await events(api, token, {"text": "yes"})
                assert not payloads(premature, "order")
                ambiguous = await events(
                    api,
                    token,
                    {
                        "text": "Yes, but make it two.",
                        "presented_id": first["confirmation_id"],
                    },
                )
                assert not payloads(ambiguous, "order")
                latest = (await api.get("/api/genie/conversation", headers=auth(token))).json()["preview"]
                if latest is None or latest["total"] != 2401:
                    await call(client, "update_cart", dish_id="D0001", quantity=7)
                    latest = payloads(await events(api, token, {"action": "preview"}), "preview")[-1]
                second = payloads(
                    await events(
                        api,
                        token,
                        {
                            "text": "Yes, go ahead.",
                            "presented_id": latest["confirmation_id"],
                        },
                    ),
                    "preview",
                )[-1]
                assert second["stage"] == 2 and second["confirmation_id"] != latest["confirmation_id"]
                assert (await api.get("/api/orders", headers=auth(token))).json() == []
                replay = await events(api, token, {"text": "yes", "presented_id": latest["confirmation_id"]})
                assert not payloads(replay, "order")
                placed = payloads(
                    await events(
                        api,
                        token,
                        {
                            "text": "हाँ ऑर्डर कर दो।",
                            "presented_id": second["confirmation_id"],
                        },
                    ),
                    "order",
                )[-1]
                assert placed["total"] == 2401 and placed["status"] == "PLACED"

                async def tracking_snapshot():
                    async with api.stream("GET", "/api/orders/events", headers=auth(token)) as stream:
                        async for line in stream.aiter_lines():
                            if line.startswith("data: "):
                                return json.loads(line[6:])

                assert (await tracking_snapshot())[0]["order_id"] == placed["order_id"]
                with Session.begin() as db:
                    order = db.scalar(select(Order).where(Order.id == placed["order_id"]))
                    order.created_at -= timedelta(seconds=120)
                assert (await tracking_snapshot())[0]["status"] == "OUT_FOR_DELIVERY"
                with Session.begin() as db:
                    order = db.get(Order, placed["order_id"])
                    order.created_at -= timedelta(minutes=order.eta_minutes, seconds=1)
                assert (await tracking_snapshot())[0]["status"] == "DELIVERED"
                assert (await call(client, "cancel_order", order_id=placed["order_id"]))[
                    "error"
                ] == "too_late_to_cancel"

    asyncio.run(run())
