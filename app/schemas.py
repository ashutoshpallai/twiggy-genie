from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]

ALLERGEN_ALIASES = {"peanuts": "peanut", "groundnut": "peanut", "nuts": "tree_nut", "tree nuts": "tree_nut",
                   "tree nut": "tree_nut", "tree_nuts": "tree_nut", "milk": "dairy", "lactose": "dairy", "eggs": "egg", "soya": "soy"}
ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}

def normalize_allergens(values):
    result={ALLERGEN_ALIASES.get(v.strip().lower(), v.strip().lower().replace(" ", "_")) for v in values if v.strip()}
    if any(v.strip().lower() in ("nuts","nut") for v in values):
        result.discard("nut")
        result.update(("peanut","tree_nut"))
    return sorted(result)

class Profile(BaseModel):
    diet: Diet = "veg"
    allergens: list[str] = []
    city: City
    budget: int = Field(500, ge=1, le=100000)
    address: str = Field("", max_length=500)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)

    @field_validator("allergens")
    @classmethod
    def clean_allergens(cls, value):
        result = normalize_allergens(value)
        if set(result) - ALLERGENS:
            raise ValueError("Unknown allergen; allowed: " + ", ".join(sorted(ALLERGENS)))
        return result

    @model_validator(mode="after")
    def coordinates_pair(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Specify both coordinates or neither")
        return self

class Signup(Profile):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=8, max_length=128)

class Login(BaseModel):
    email: str
    password: str = Field(max_length=128)

class DishOut(BaseModel):
    dish_id: str
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int

class RestaurantOut(BaseModel):
    restaurant_id: str
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int
    delivery_eta_minutes: int
    matching_dishes: list[DishOut]

class BatchCartItem(BaseModel):
    dish_id: str = Field(min_length=1, max_length=100)
    quantity: int = Field(ge=1, le=100)

class CartLine(DishOut):
    quantity: int
    line_total: int
    restaurant_name: str

class CartOut(BaseModel):
    items: list[CartLine]
    total: int
    budget: int
    eta_minutes: int
    revision: int

class PreviewOut(CartOut):
    confirmation_id: str
    expires_in_seconds: int
    requires_extra_confirmation: bool
    address: str
    city: str

class OrderOut(BaseModel):
    order_id: str
    status: str
    items: list[CartLine]
    total: int
    eta_minutes: int
    address: str
    city: str
    placed_at: float
    timeline: list[str]

class SearchOut(BaseModel):
    restaurants: list[RestaurantOut]
    count: int

class MenuOut(BaseModel):
    restaurant_id: str
    restaurant_name: str
    is_open: bool
    dishes: list[DishOut]
