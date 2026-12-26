"""Validated vocabularies derived from the supplied dataset README and files.

Source: data/import/twiggy_genie_v1/README.md, restaurants.json, dishes.json.
"""

DIETS = ("veg", "nonveg", "jain", "eggetarian")

# Dataset dish classification values.
VEG_TYPES = ("veg", "egg", "nonveg")

# Six cities present in restaurants.json (20 restaurants each).
CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")

# Allergen vocabulary present in dishes.json.
ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

CUISINES = (
    "South Indian",
    "Chinese",
    "Street Food",
    "Healthy",
    "North Indian",
    "Seafood",
    "Biryani",
    "Desserts",
)

HIGH_VALUE_THRESHOLD_PAISE = 200000  # Rs 2,000
MAX_CART_QUANTITY = 20

# City centroid fallback coordinates computed from restaurants.json lat/lng
# (the dataset has no user coordinates; documented fallback for ETA travel).
CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.96801, 77.58710),
    "Mumbai": (19.05897, 72.87822),
    "Delhi": (28.62248, 77.21457),
    "Hyderabad": (17.38923, 78.48036),
    "Pune": (18.51159, 73.87447),
    "Chennai": (13.06893, 80.27467),
}
