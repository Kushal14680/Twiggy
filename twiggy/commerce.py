from datetime import timedelta
from uuid import uuid4

from sqlalchemy import delete, select

from .catalog import declared_allergens, dish_view, fits_diet
from .db import Session, now
from .models import CartLine, Confirmation, Credential, Dish, Order, RateBucket, Restaurant, User
from .profiles import effective_allergens, effective_diet

HIGH_VALUE = 2_000
CONFIRMATION_TTL = timedelta(minutes=5)
STEPS = [(12, "ACCEPTED"), (30, "PREPARING"), (65, "OUT_FOR_DELIVERY")]
TERMINAL = {"DELIVERED", "CANCELLED"}


class CommerceError(Exception):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.status = status


def get_user(db, user_id, *, lock=False):
    statement = select(User).where(
        User.id == user_id, (User.expires_at.is_(None) | (User.expires_at > now()))
    )
    user = db.scalar(statement.with_for_update() if lock else statement)
    if not user:
        raise CommerceError("unauthorized", "Sign in to continue.", 401)
    return user


def lines(db, user):
    return db.execute(
        select(CartLine, Dish, Restaurant)
        .join(Dish, Dish.id == CartLine.dish_id)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(CartLine.user_id == user.id)
        .order_by(Dish.id)
    ).all()


def cart(db, user):
    rows = lines(db, user)
    items = [
        {
            **dish_view(dish, restaurant, user),
            "quantity": line.quantity,
            "line_total": dish.price * line.quantity,
        }
        for line, dish, restaurant in rows
    ]
    total = sum(item["line_total"] for item in items)
    return {
        "items": items,
        "total": total,
        "currency": "INR",
        "restaurant_id": rows[0][2].id if rows else None,
        "restaurant_name": rows[0][2].name if rows else None,
        "eta_minutes": max((item["eta_minutes"] for item in items if item["eta_minutes"] is not None), default=None),
        "revision": user.cart_revision,
        "saved_budget": user.budget,
        "order_limit": user.order_limit,
        "order_restrictions": user.order_restrictions,
        "above_saved_budget": user.budget is not None and total > user.budget,
    }


def validate_dish(user, dish, restaurant):
    if not restaurant.is_open:
        raise CommerceError("restaurant_closed", "This restaurant is closed.", 409)
    if restaurant.city != user.city:
        raise CommerceError("outside_delivery_city", "This restaurant is outside your delivery city.")
    if not fits_diet(dish, effective_diet(user)):
        raise CommerceError("diet_conflict", "This dish conflicts with your dietary restrictions.")
    if conflict := declared_allergens(dish).intersection(effective_allergens(user)):
        raise CommerceError(
            "allergen_conflict", f"This dish conflicts with your allergens ({', '.join(sorted(conflict))})."
        )


def update(db, user, dish_id, quantity, *, increment=False, swap_dish_id=None, clear=False):
    existing = {line.dish_id: line for line, _, _ in lines(db, user)}
    desired = {key: value.quantity for key, value in existing.items()}
    if clear:
        desired = {}
    else:
        if not dish_id:
            raise CommerceError("dish_required", "Choose a dish to edit.")
        if swap_dish_id:
            if dish_id not in desired or dish_id == swap_dish_id:
                raise CommerceError("invalid_swap", "Choose a cart item and a different replacement.")
            quantity = quantity if quantity is not None else desired[dish_id]
            desired.pop(dish_id)
            dish_id = swap_dish_id
            quantity += desired.get(dish_id, 0)
        elif increment:
            quantity += desired.get(dish_id, 0)
        if quantity is None or not 0 <= quantity <= 99:
            raise CommerceError("invalid_quantity", "Quantity must be from 0 to 99.")
        if quantity == 0:
            desired.pop(dish_id, None)
        else:
            desired[dish_id] = quantity

    if desired == {key: value.quantity for key, value in existing.items()}:
        return cart(db, user)

    if len(desired) > 30:
        raise CommerceError("cart_full", "The cart can hold up to 30 different dishes.")
    restaurants, total = set(), 0
    for key, count in desired.items():
        dish = db.get(Dish, key)
        if not dish:
            raise CommerceError("dish_not_found", "Dish not found.", 404)
        restaurant = db.get(Restaurant, dish.restaurant_id)
        restaurants.add(restaurant.id)
        total += dish.price * count
        if count > existing.get(key, CartLine(quantity=0)).quantity:
            validate_dish(user, dish, restaurant)
    if len(restaurants) > 1:
        raise CommerceError(
            "mixed_restaurants", "Your cart can contain dishes from one restaurant at a time.", 409
        )
    previous_total = sum(dish.price * line.quantity for line, dish, _ in lines(db, user))
    if user.order_limit is not None and total > user.order_limit and total >= previous_total:
        raise CommerceError(
            "order_limit_exceeded", f"The cart exceeds your ₹{user.order_limit} order limit.", 409
        )
    for key, line in existing.items():
        if key in desired:
            line.quantity = desired.pop(key)
        else:
            db.delete(line)
    for key, count in desired.items():
        db.add(CartLine(user_id=user.id, dish_id=key, quantity=count))
    user.cart_revision += 1
    user.pending_preview = None
    db.flush()
    return cart(db, user)


def validate_cart(db, user):
    rows = lines(db, user)
    if not rows:
        raise CommerceError("empty_cart", "Add a dish to your cart first.", 409)
    for _, dish, restaurant in rows:
        validate_dish(user, dish, restaurant)
    snapshot = cart(db, user)
    if user.order_limit is not None and snapshot["total"] > user.order_limit:
        raise CommerceError(
            "order_limit_exceeded", f"The cart exceeds your ₹{user.order_limit} order limit.", 409
        )
    return snapshot


def preview(db, user, snapshot=None, stage=1):
    snapshot = snapshot if snapshot is not None else validate_cart(db, user)
    confirmation = Confirmation(
        id=str(uuid4()),
        user_id=user.id,
        cart_revision=user.cart_revision,
        profile_revision=user.profile_revision,
        quoted_total=snapshot["total"],
        stage=stage,
        expires_at=now() + CONFIRMATION_TTL,
    )
    db.add(confirmation)
    return {
        **snapshot,
        "confirmation_id": confirmation.id,
        "profile_revision": confirmation.profile_revision,
        "stage": stage,
        "approval_count": 2 if snapshot["total"] > HIGH_VALUE else 1,
        "expires_at": confirmation.expires_at.isoformat(),
        "status": "AWAITING_APPROVAL",
    }


def order_view(order):
    return {
        "order_id": order.id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": order.restaurant_name,
        "items": order.items,
        "total": order.total,
        "currency": "INR",
        "eta_minutes": order.eta_minutes,
        "status": order.status,
        "timeline": order.timeline,
        "created_at": order.created_at.isoformat(),
        "payment": "SIMULATED_REFUND" if order.status == "CANCELLED" else "SIMULATED_PAID",
        "can_cancel": order.status in {"PLACED", "ACCEPTED"},
    }


def place(db, user, confirmation_id, approved, approve_budget_overage=False):
    if not approved:
        raise CommerceError("approval_required", "Get explicit approval of the displayed preview first.", 409)
    existing = db.scalar(
        select(Order).where(Order.user_id == user.id, Order.confirmation_id == confirmation_id).with_for_update()
    )
    if existing:
        advance(existing, now())
        return order_view(existing)
    confirmation = db.get(Confirmation, confirmation_id)
    if not confirmation or confirmation.user_id != user.id:
        raise CommerceError("confirmation_not_found", "Confirmation not found.", 404)
    if (
        confirmation.consumed
        or confirmation.expires_at <= now()
        or confirmation.cart_revision != user.cart_revision
        or confirmation.profile_revision != user.profile_revision
    ):
        raise CommerceError(
            "stale_confirmation", "The preview expired or changed. Review a fresh preview.", 409
        )
    snapshot = validate_cart(db, user)
    if confirmation.quoted_total != snapshot["total"]:
        raise CommerceError("stale_confirmation", "The total has changed. Review a fresh preview.", 409)
    if snapshot["above_saved_budget"] and not approve_budget_overage:
        raise CommerceError(
            "budget_approval_required", "Explicitly approve going over the saved budget.", 409
        )
    confirmation.consumed = True
    if snapshot["total"] > HIGH_VALUE and confirmation.stage == 1:
        # Keep other stage-one previews from advancing this same cart a second time.
        user.cart_revision += 1
        snapshot["revision"] = user.cart_revision
        user.pending_preview = None
        return preview(db, user, snapshot, stage=2)
    placed_at = now()
    order = Order(
        id=str(uuid4()),
        user_id=user.id,
        confirmation_id=confirmation.id,
        restaurant_id=snapshot["restaurant_id"],
        restaurant_name=snapshot["restaurant_name"],
        items=snapshot["items"],
        total=snapshot["total"],
        eta_minutes=snapshot["eta_minutes"],
        status="PLACED",
        created_at=placed_at,
        timeline=[{"status": "PLACED", "at": placed_at.isoformat()}],
    )
    db.add(order)
    db.execute(delete(CartLine).where(CartLine.user_id == user.id))
    user.cart_revision += 1
    user.pending_preview = None
    user.order_restrictions = None
    return order_view(order)


def advance(order, at):
    if order.status in TERMINAL:
        return
    known = {item["status"] for item in order.timeline}
    for seconds, status in (*STEPS, (order.eta_minutes * 60, "DELIVERED")):
        due = order.created_at + timedelta(seconds=seconds)
        if due <= at and status not in known:
            order.status = status
            order.timeline = [*order.timeline, {"status": status, "at": due.isoformat()}]


def find_order(db, user, order_id=None, *, lock=False):
    query = select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc(), Order.id.desc())
    if order_id:
        query = query.where(Order.id == order_id)
    order = db.scalar(query.limit(1).with_for_update() if lock else query.limit(1))
    if not order:
        raise CommerceError("order_not_found", "Order not found.", 404)
    return order


def track(db, user, order_id=None):
    order = find_order(db, user, order_id, lock=True)
    advance(order, now())
    return order_view(order)


def usual_order(db, user):
    orders = db.scalars(
        select(Order)
        .join(Restaurant, Order.restaurant_id == Restaurant.id)
        .where(Order.user_id == user.id, Order.status == "DELIVERED", Restaurant.city == user.city)
        .order_by(Order.created_at.desc(), Order.id.desc())
        .limit(20)
    )
    seen = set()
    for order in orders:
        items = tuple(sorted((item["dish_id"], item["quantity"]) for item in order.items))
        key = (order.restaurant_id, items)
        if key in seen:
            return {
                "restaurant_id": order.restaurant_id,
                "restaurant_name": order.restaurant_name,
                "items": [{"dish_id": dish_id, "quantity": quantity} for dish_id, quantity in items],
            }
        seen.add(key)
    return None


def cancel(db, user, order_id=None):
    order = find_order(db, user, order_id, lock=True)
    at = now()
    advance(order, at)
    if order.status == "CANCELLED":
        return order_view(order)
    if order.status not in {"PLACED", "ACCEPTED"}:
        raise CommerceError(
            "too_late_to_cancel", "This order has started preparation and can no longer be cancelled.", 409
        )
    order.timeline = [*order.timeline, {"status": "CANCELLED", "at": at.isoformat()}]
    order.status = "CANCELLED"
    return order_view(order)


def sweep_orders():
    with Session.begin() as db:
        at = now()
        orders = db.scalars(
            select(Order).where(~Order.status.in_(TERMINAL)).with_for_update(skip_locked=True)
        )
        for order in orders:
            advance(order, at)


def sweep_expired():
    with Session.begin() as db:
        at = now()
        for model in (Credential, RateBucket, Confirmation, User):
            db.execute(delete(model).where(model.expires_at <= at))
