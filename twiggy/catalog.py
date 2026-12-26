import math
import re

from sqlalchemy import select

from .models import Dish, Restaurant
from .profiles import CITY_CENTERS, effective_allergens, effective_diet, normalize_allergen

DESSERT = re.compile(
    r"gulab|rasmalai|rasgulla|kheer|kulfi|halwa|ice cream|brownie|cake|jalebi|mishti|falooda|fruit custard|chikki",
    re.IGNORECASE,
)
NAME_ALLERGENS = {
    "egg": r"\begg\b",
    "dairy": r"\b(paneer|cheese|butter|ghee|curd|cream|lassi|kulfi|rasmalai|raita|buttermilk|yogurt|milk)\b",
    "shellfish": r"\b(prawns?|shrimps?|crabs?|lobsters?|oysters?|squid)\b",
    "fish": r"\b(fish|pomfret|salmon|tuna)\b",
    "peanut": r"\b(peanuts?|groundnuts?)\b",
    "tree_nut": r"\b(cashews?|almonds?|pistachios?|walnuts?|tree nuts?)\b",
    "gluten": r"\b(wheat|maida|rava|bread|naan|pav)\b",
    "soy": r"\b(soy|soya|tofu)\b",
    "sesame": r"\b(sesame|tahini)\b",
}
NAME_ALLERGENS = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in NAME_ALLERGENS.items()}
ANIMAL = re.compile(
    r"\b(chicken|mutton|lamb|beef|pork|keema|meat|duck|fish|prawn|shrimp|crab)s?\b", re.IGNORECASE
)


def eta(dish, restaurant, user):
    lat, lng = (user.lat, user.lng) if user.lat is not None else CITY_CENTERS[user.city]
    lat1, lat2 = map(math.radians, (lat, restaurant.lat))
    delta = math.radians(restaurant.lng - lng)
    chord = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta / 2) ** 2
    distance_km = 6371 * 2 * math.asin(math.sqrt(min(1, chord)))
    return dish.prep_minutes + 3 + math.ceil(distance_km * 60 / 24)


def declared_allergens(dish):
    names = {normalize_allergen(value) for value in dish.allergens}
    names.update(name for name, pattern in NAME_ALLERGENS.items() if pattern.search(dish.name))
    if dish.veg_type == "egg":
        names.add("egg")
    return names


def fits_diet(dish, diet):
    allergens = declared_allergens(dish)
    meat = dish.veg_type == "nonveg" or ANIMAL.search(dish.name) or {"fish", "shellfish"} & allergens
    if diet == "nonveg":
        return True
    if diet in {"egg", "eggetarian"}:
        return not meat
    veg = not meat and dish.veg_type == "veg" and "egg" not in allergens
    return veg and (diet != "jain" or dish.jain_friendly)


def dish_view(dish, restaurant, user):
    return {
        "dish_id": dish.id,
        "name": dish.name,
        "price": dish.price,
        "rating": dish.rating,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": sorted(declared_allergens(dish)),
        "eta_minutes": eta(dish, restaurant, user) if restaurant.city == user.city else None,
    }


def restaurant_view(restaurant):
    return {
        "restaurant_id": restaurant.id,
        "name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "rating": restaurant.rating,
        "is_open": restaurant.is_open,
        "open_hours": restaurant.open_hours,
        "price_band": restaurant.price_band,
    }


def matches_name(query, dish, restaurant):
    if not query:
        return True
    terms = re.findall(r"\w+", query.casefold())
    if query.casefold().strip() in {"dessert", "desserts", "sweet", "sweets"}:
        return bool(DESSERT.search(dish.name))
    haystack = f"{dish.name} {restaurant.name} {restaurant.cuisine}".casefold()
    return all(term in haystack or (term.endswith("s") and term[:-1] in haystack) for term in terms)


def search(
    db,
    user,
    *,
    query=None,
    restaurant_name=None,
    city=None,
    cuisine=None,
    diet=None,
    exclude_allergens=(),
    max_price=None,
    min_price=None,
    min_rating=None,
    min_restaurant_rating=None,
    min_spice=None,
    max_spice=None,
    max_eta=None,
    limit=8,
    respect_order_limit=True,
):
    if city and city.casefold() != user.city.casefold():
        return {"restaurants": [], "message": f"Change your delivery city from {user.city} to search there."}
    filters = [Restaurant.city == user.city, Restaurant.is_open.is_(True)]
    if max_price is not None:
        filters.append(Dish.price <= max_price)
    if min_price is not None:
        filters.append(Dish.price >= min_price)
    if min_rating is not None:
        filters.append(Dish.rating >= min_rating)
    if min_restaurant_rating is not None:
        filters.append(Restaurant.rating >= min_restaurant_rating)
    if min_spice is not None:
        filters.append(Dish.spice_level >= min_spice)
    if max_spice is not None:
        filters.append(Dish.spice_level <= max_spice)

    excluded = effective_allergens(user) | {normalize_allergen(value) for value in exclude_allergens}
    user_diet = effective_diet(user)
    order_limit = user.order_limit if respect_order_limit else None
    budget = min(value for value in (user.budget, order_limit, 1_000_001) if value is not None)
    excluded_matches = set()
    ranked = []
    for dish, restaurant in db.execute(select(Dish, Restaurant).join(Restaurant).where(*filters)):
        if cuisine and cuisine.casefold() not in restaurant.cuisine.casefold():
            continue
        if restaurant_name and restaurant_name.casefold() not in restaurant.name.casefold():
            continue
        if not matches_name(query, dish, restaurant):
            continue
        if not fits_diet(dish, user_diet) or (diet and not fits_diet(dish, diet)):
            continue
        delivery_eta = eta(dish, restaurant, user)
        if (max_eta is not None and delivery_eta > max_eta) or (
            order_limit is not None and dish.price > order_limit
        ):
            continue
        if conflict := declared_allergens(dish) & excluded:
            excluded_matches.update(conflict)
            continue
        ranked.append(
            ((dish.price > budget, -dish.rating, delivery_eta, dish.price, dish.id), dish, restaurant)
        )
    groups = {}
    selected = 0
    for _, dish, restaurant in sorted(ranked, key=lambda result: result[0]):
        group = groups.setdefault(restaurant.id, {**restaurant_view(restaurant), "matching_dishes": []})
        if len(group["matching_dishes"]) < 3:
            group["matching_dishes"].append(dish_view(dish, restaurant, user))
            selected += 1
        if selected >= limit:
            break
    return {
        "restaurants": list(groups.values()),
        "saved_budget": user.budget,
        "order_limit": user.order_limit,
        "excluded_allergens": sorted(excluded_matches) if not groups else [],
    }


def menu(db, user, restaurant_id):
    restaurant = db.get(Restaurant, restaurant_id)
    if not restaurant or restaurant.city != user.city:
        return None
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id))
    diet, allergens = effective_diet(user), effective_allergens(user)
    return {
        **restaurant_view(restaurant),
        "dishes": [
            dish_view(dish, restaurant, user)
            for dish in dishes
            if fits_diet(dish, diet) and not declared_allergens(dish).intersection(allergens)
        ],
    }
