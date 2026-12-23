from asyncio import sleep, to_thread
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sse_starlette import EventSourceResponse, JSONServerSentEvent

from . import catalog, commerce
from .db import Session, now, settings
from .models import Order
from .profiles import CITY_CENTERS, Profile, public_profile
from .security import (
    COOKIE,
    EVAL_TTL,
    MCP_TTL,
    SESSION_TTL,
    create_user,
    identity,
    issue,
    login,
    passwords,
    rate_allowed,
    revoke,
)

api = APIRouter(prefix="/api")


def check_origin(request):
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") not in settings.browser_origins:
        raise HTTPException(403, "This origin is not allowed.")


def source_ip(request):
    return request.client.host if request.client else "unknown"


def limit(request, scope, maximum, seconds=3600):
    if not rate_allowed(scope, source_ip(request), maximum, seconds):
        raise HTTPException(429, "Too many requests. Try again later.", headers={"Retry-After": str(seconds)})


def request_credential(request):
    scheme, _, bearer = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        return bearer, "mcp"
    return request.cookies.get(COOKIE), "session"


def require_user(request: Request):
    token, kind = request_credential(request)
    user_id = identity(token, kind)
    if not user_id:
        raise HTTPException(401, "Sign in to continue.")
    return user_id


def require_session(request: Request):
    user_id = identity(request.cookies.get(COOKIE), "session")
    if not user_id:
        raise HTTPException(401, "Sign in in the browser to continue.")
    return user_id


UserID = Annotated[str, Depends(require_user)]
BrowserUserID = Annotated[str, Depends(require_session)]


class Signup(Profile):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)


class Login(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class EvalProfile(Profile):
    profile: Profile | None = None
    city: str = "Bengaluru"


class CartEdit(BaseModel):
    dish_id: str | None = Field(default=None, max_length=32)
    quantity: int | None = Field(default=None, ge=0, le=99)
    swap_dish_id: str | None = Field(default=None, max_length=32)
    clear: bool = False
    increment: bool = False


def attach_cookie(response, token):
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(SESSION_TTL.total_seconds()),
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
        path="/",
    )


@api.get("/cities")
def cities():
    return CITY_CENTERS


@api.post("/auth/signup", status_code=201)
def signup(payload: Signup, request: Request, response: Response):
    limit(request, "signup", 20)
    profile = Profile(**payload.model_dump(exclude={"email", "password"}))
    hashed = passwords.hash(payload.password)
    try:
        with Session.begin() as db:
            user = create_user(db, profile, str(payload.email).lower(), hashed)
            token = issue(db, user, "session", SESSION_TTL)
    except IntegrityError as error:
        raise HTTPException(409, "This email already has an account.") from error
    revoke(request.cookies.get(COOKIE), "session")
    attach_cookie(response, token)
    return public_profile(user)


@api.post("/auth/login")
def sign_in(payload: Login, request: Request, response: Response):
    limit(request, "login", 20, 900)
    with Session.begin() as db:
        user = login(db, str(payload.email).lower(), payload.password)
        if not user:
            raise HTTPException(401, "Email or password is incorrect.")
        token = issue(db, user, "session", SESSION_TTL)
    revoke(request.cookies.get(COOKIE), "session")
    attach_cookie(response, token)
    return public_profile(user)


@api.post("/auth/logout", status_code=204)
def sign_out(request: Request, response: Response):
    revoke(request.cookies.get(COOKIE), "session")
    response.delete_cookie(COOKIE, secure=settings.cookie_secure, httponly=True, samesite="lax")


@api.post("/auth/mcp-token")
def personal_token(user_id: BrowserUserID, request: Request):
    limit(request, "personal-mcp", 30)
    with Session.begin() as db:
        token = issue(db, commerce.get_user(db, user_id), "mcp", MCP_TTL)
    return {"token": token}


@api.delete("/auth/mcp-token", status_code=204)
def revoke_personal_token(user_id: BrowserUserID):
    from sqlalchemy import delete

    from .models import Credential

    with Session.begin() as db:
        db.execute(delete(Credential).where(Credential.user_id == user_id, Credential.kind == "mcp"))


@api.post("/eval/token")
def eval_token(payload: EvalProfile, request: Request):
    if not settings.eval_enabled:
        raise HTTPException(404, "Evaluator accounts are disabled.")
    limit(request, "eval-mcp", settings.eval_per_hour)
    profile = payload.profile or Profile(**payload.model_dump(exclude={"profile"}))
    with Session.begin() as db:
        user = create_user(db, profile, expires_at=now() + EVAL_TTL)
        token = issue(db, user, "mcp", EVAL_TTL)
    return {"token": token}


@api.get("/profile")
def profile(user_id: UserID):
    with Session() as db:
        return public_profile(commerce.get_user(db, user_id))


@api.put("/profile")
def save_profile(payload: Profile, user_id: UserID):
    with Session.begin() as db:
        user = commerce.get_user(db, user_id, lock=True)
        if user.city != payload.city and any(
            restaurant.city != payload.city for _, _, restaurant in commerce.lines(db, user)
        ):
            commerce.update(db, user, None, None, clear=True)
        for key, value in payload.model_dump().items():
            setattr(user, key, value)
        user.profile_revision += 1
        user.pending_preview = None
        return public_profile(user)


@api.get("/restaurants")
def restaurants(
    user_id: UserID,
    query: str | None = None,
    cuisine: str | None = None,
    max_price: int | None = None,
    max_eta: int | None = None,
    min_rating: float | None = None,
    min_spice: int | None = None,
):
    with Session() as db:
        user = commerce.get_user(db, user_id)
        return catalog.search(
            db,
            user,
            query=query,
            cuisine=cuisine,
            max_price=max_price,
            max_eta=max_eta,
            min_rating=min_rating,
            min_spice=min_spice,
            limit=20,
            respect_order_limit=False,
        )


@api.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user_id: UserID):
    with Session() as db:
        result = catalog.menu(db, commerce.get_user(db, user_id), restaurant_id)
    if result is None:
        raise HTTPException(404, "Restaurant not found in your city.")
    return result


@api.get("/cart")
def get_cart(user_id: UserID):
    with Session.begin() as db:
        return commerce.cart(db, commerce.get_user(db, user_id, lock=True))


@api.patch("/cart")
def edit_cart(payload: CartEdit, user_id: UserID):
    if payload.increment and not payload.quantity:
        raise HTTPException(422, "Enter a positive quantity to add.")
    with Session.begin() as db:
        user = commerce.get_user(db, user_id, lock=True)
        return commerce.update(db, user, **payload.model_dump())


@api.get("/orders")
def orders(user_id: UserID):
    return order_snapshot(user_id)[0]


def order_snapshot(user_id: str):
    with Session.begin() as db:
        user = commerce.get_user(db, user_id)
        records = db.scalars(
            select(Order)
            .where(Order.user_id == user_id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(20)
            .with_for_update()
        )
        result = []
        for order in records:
            commerce.advance(order, now())
            result.append(commerce.order_view(order))
        return result, {"cart_revision": user.cart_revision, "profile_revision": user.profile_revision}


@api.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user_id: UserID):
    with Session.begin() as db:
        return commerce.cancel(db, commerce.get_user(db, user_id), order_id)


@api.get("/orders/events")
async def order_events(request: Request, user_id: UserID):
    token, kind = request_credential(request)

    async def generate():
        previous_orders = previous_revisions = None
        while not await request.is_disconnected():
            if not await to_thread(identity, token, kind):
                return
            current, revisions = await to_thread(order_snapshot, user_id)
            if current != previous_orders:
                yield JSONServerSentEvent(data=current, event="orders")
                previous_orders = current
            if revisions != previous_revisions:
                yield JSONServerSentEvent(data=revisions, event="checkout")
                previous_revisions = revisions
            await sleep(2)

    return EventSourceResponse(generate(), ping=15, headers={"Cache-Control": "no-store"})
