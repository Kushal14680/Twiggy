import re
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
ALLERGEN_ALIASES = {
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
DIET_LEVEL = {"nonveg": 0, "egg": 1, "eggetarian": 1, "veg": 2, "jain": 3}
ALLERGEN_TERM = r"\b(?:" + "|".join(
    re.escape(name.replace("_", " ")) for name in sorted(ALLERGENS | ALLERGEN_ALIASES.keys(), key=len, reverse=True)
) + r")\b"
ALLERGEN_LIST = re.compile(
    r"\b(?:no|without|avoid|allergic to|allergy to|bina)\s+"
    rf"(?P<allergens>{ALLERGEN_TERM}(?:\s*(?:,\s*(?:and\s+)?|\band\b\s*|\bor\b\s*){ALLERGEN_TERM})*)"
)
ALLERGEN_SUFFIX = re.compile(rf"(?P<allergen>{ALLERGEN_TERM})(?:[-\s]+free|\s+allergy\b)")
DIET_TERM = re.compile(r"\b(jain|vegetarian|veg|eggetarian)\b")
NEGATED_DIET = re.compile(r"(?:\bnon[- ]?|\b(?:not|no)\s+(?:an?\s+)?)$")
NEGATED_RESTRICTION = re.compile(r"\b(?:not|never|don['’]t|do not)\s+$")


def normalize_allergen(value: str) -> str:
    name = value.lower().strip().replace("-", "_").replace(" ", "_")
    return ALLERGEN_ALIASES.get(name, name)


def stricter_diet(first, second):
    return max(first, second, key=DIET_LEVEL.__getitem__)


def effective_diet(user):
    return stricter_diet(user.diet, (user.order_restrictions or {}).get("diet", "nonveg"))


def effective_allergens(user):
    return set(user.allergens) | set((user.order_restrictions or {}).get("allergens", ()))


def stated_restrictions(text, current):
    text = text.casefold()
    restrictions = dict(current or {})
    allergens = set(restrictions.get("allergens", ()))
    for match in ALLERGEN_LIST.finditer(text):
        if not NEGATED_RESTRICTION.search(text[: match.start()]):
            allergens.update(normalize_allergen(name) for name in re.findall(ALLERGEN_TERM, match["allergens"]))
    for match in ALLERGEN_SUFFIX.finditer(text):
        if not NEGATED_RESTRICTION.search(text[: match.start()]):
            allergens.add(normalize_allergen(match["allergen"]))
    if allergens:
        restrictions["allergens"] = sorted(allergens)
    for match in DIET_TERM.finditer(text):
        if not NEGATED_DIET.search(text[: match.start()]):
            diet = {"vegetarian": "veg", "eggetarian": "egg"}.get(match[0], match[0])
            restrictions["diet"] = stricter_diet(restrictions.get("diet", "nonveg"), diet)
    return restrictions or None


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
