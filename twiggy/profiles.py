from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CITY_CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.076, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
Diet = Literal["veg", "nonveg", "egg", "eggetarian", "jain"]
ALLERGENS = {
    "peanut",
    "tree_nut",
    "dairy",
    "gluten",
    "egg",
    "soy",
    "shellfish",
    "fish",
    "sesame",
}


def normalize_allergen(value: str) -> str:
    name = value.lower().strip().replace("-", "_").replace(" ", "_")
    alias = {
        "peanuts": "peanut",
        "groundnut": "peanut",
        "groundnuts": "peanut",
        "nuts": "tree_nut",
        "tree_nuts": "tree_nut",
        "milk": "dairy",
        "eggs": "egg",
        "soya": "soy",
        "wheat": "gluten",
        "prawns": "shellfish",
        "shrimp": "shellfish",
    }
    return alias.get(name, name)


class Profile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(default="Guest", min_length=1, max_length=80)
    city: str
    diet: Diet = "nonveg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    budget: int | None = Field(default=None, gt=0, le=1_000_000)
    address: str | None = Field(default=None, max_length=300)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def valid_city(cls, value: str) -> str:
        aliases = {"bangalore": "Bengaluru", "new delhi": "Delhi"}
        city = aliases.get(value.casefold(), value.title())
        if city not in CITY_CENTERS:
            raise ValueError("Choose a supported city")
        return city

    @field_validator("diet", mode="before")
    @classmethod
    def valid_diet(cls, value):
        if not isinstance(value, str):
            return value
        diet = value.strip().lower()
        aliases = {"vegetarian": "veg", "non-vegetarian": "nonveg", "non-veg": "nonveg", "eggetarian": "egg"}
        return aliases.get(diet, diet)

    @field_validator("allergens")
    @classmethod
    def valid_allergens(cls, values):
        normalized = sorted({normalize_allergen(value) for value in values})
        if not set(normalized) <= ALLERGENS:
            raise ValueError("Choose allergens from the supported list")
        return normalized

    @model_validator(mode="after")
    def valid_pin(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Provide both latitude and longitude")
        return self


def public_profile(user):
    return {field: getattr(user, field) for field in Profile.model_fields}
