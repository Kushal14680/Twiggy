from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel


class DishResult(BaseModel):
    dish_id: str
    name: str
    price: int
    rating: float
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    eta_minutes: int | None


class RestaurantResult(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int


class SearchMatch(RestaurantResult):
    matching_dishes: list[DishResult]


class SearchResult(BaseModel):
    restaurants: list[SearchMatch]
    saved_budget: int | None = None
    order_limit: int | None = None
    excluded_allergens: list[str] = Field(default_factory=list)
    message: str | None = None


class MenuResult(RestaurantResult):
    dishes: list[DishResult]


class CartItem(DishResult):
    quantity: int
    line_total: int


class OrderRestrictions(BaseModel):
    diet: Literal["egg", "veg", "jain"] | None = None
    allergens: list[str] = Field(default_factory=list)


class CartResult(BaseModel):
    items: list[CartItem]
    total: int
    currency: Literal["INR"]
    restaurant_id: str | None
    restaurant_name: str | None
    eta_minutes: int | None
    revision: int
    saved_budget: int | None
    order_limit: int | None
    order_restrictions: OrderRestrictions | None = None
    above_saved_budget: bool


class PreviewResult(CartResult):
    confirmation_id: str
    profile_revision: int
    stage: Literal[1, 2]
    approval_count: Literal[1, 2]
    expires_at: str
    status: Literal["AWAITING_APPROVAL"]


OrderStatus = Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


class StatusChange(BaseModel):
    status: OrderStatus
    at: str


class OrderResult(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    items: list[CartItem]
    total: int
    currency: Literal["INR"]
    eta_minutes: int
    status: OrderStatus
    timeline: list[StatusChange]
    created_at: str
    payment: Literal["SIMULATED_PAID", "SIMULATED_REFUND"]
    can_cancel: bool


class PlacementResult(RootModel[PreviewResult | OrderResult]):
    model_config = ConfigDict(json_schema_extra={"type": "object"})
