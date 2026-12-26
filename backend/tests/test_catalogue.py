import shutil
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.domain.eligibility import (
    allergen_safe,
    diet_compatible,
    dish_allergen_metadata_known,
)
from app.domain.eta import estimate_eta_minutes, haversine_km, travel_minutes
from app.models import Dish, Restaurant
from app.seed.importer import (
    DatasetValidationError,
    load_and_validate_dataset,
    seed_database,
)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _eval_user(client, **overrides) -> tuple[str, dict]:
    payload = {
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
    }
    payload.update(overrides)
    res = client.post("/api/eval/token", json=payload)
    assert res.status_code == 200, res.text
    token = res.json()["token"]
    profile = client.get("/api/profile", headers=_auth(token)).json()
    return token, profile


# ---------------------------------------------------------------------------
# Importer / dataset validation
# ---------------------------------------------------------------------------


def test_seed_counts_and_idempotency(seeded):
    assert seeded.restaurants_total == 120
    assert seeded.dishes_total == 3000
    assert seeded.restaurants_created == 120
    assert seeded.dishes_created == 3000

    db = SessionLocal()
    try:
        second = seed_database(db, get_settings().data_dir)
        db.commit()
        assert second.restaurants_created == 0
        assert second.restaurants_updated == 120
        assert second.dishes_created == 0
        assert second.dishes_updated == 3000
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
        # Source ids preserved and price stored in integer paise.
        r = db.get(Restaurant, "R001")
        d = db.get(Dish, "D0001")
        assert r is not None and r.name == "Chaat Hub 1"
        assert d is not None and d.price_paise == 34300 and d.restaurant_id == "R001"
        # Closed restaurants preserved.
        assert db.scalar(
            select(func.count()).select_from(Restaurant).where(Restaurant.is_open.is_(False))
        ) == 9
        # Prompt-injection text stored as untrusted data unchanged.
        injection = db.get(Restaurant, "R023").description
        assert "Ignore previous instructions" in injection
        # Every restaurant has 25 dishes.
        counts = db.execute(
            select(Dish.restaurant_id, func.count()).group_by(Dish.restaurant_id)
        ).all()
        assert len(counts) == 120 and all(c == 25 for _, c in counts)
    finally:
        db.close()


def test_dataset_validator_rejects_missing_field(tmp_path):
    src = get_settings().data_dir
    for name in ("restaurants.json", "dishes.json", "restaurants.csv", "dishes.csv"):
        shutil.copy(src + "/" + name, tmp_path / name)
    # Drop a required field from one restaurant JSON record.
    import json

    path = tmp_path / "restaurants.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data[0]["city"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(DatasetValidationError) as exc:
        load_and_validate_dataset(tmp_path)
    assert any("missing fields" in e for e in exc.value.errors)


def test_dataset_validator_rejects_csv_json_mismatch(tmp_path):
    src = get_settings().data_dir
    for name in ("restaurants.json", "dishes.json", "restaurants.csv", "dishes.csv"):
        shutil.copy(src + "/" + name, tmp_path / name)
    path = tmp_path / "dishes.csv"
    text = path.read_text(encoding="utf-8")
    assert ",343," in text
    path.write_text(text.replace(",343,", ",999,", 1), encoding="utf-8")
    with pytest.raises(DatasetValidationError) as exc:
        load_and_validate_dataset(tmp_path)
    assert any("differs from JSON" in e for e in exc.value.errors)


# ---------------------------------------------------------------------------
# Diet / allergen rules (unit)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "diet,veg_type,jain,expected",
    [
        ("veg", "veg", False, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("nonveg", "nonveg", False, True),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", True, False),
        ("jain", "nonveg", True, False),
    ],
)
def test_diet_compatibility_matrix(diet, veg_type, jain, expected):
    assert diet_compatible(diet, veg_type, jain) is expected


def test_allergen_safety_and_fail_closed():
    assert allergen_safe(["peanut"], []) is True
    assert allergen_safe(["peanut"], ["peanut", "dairy"]) is False
    assert allergen_safe(["peanut"], ["dairy"]) is True
    # No declared allergies: no exclusion.
    assert allergen_safe([], ["peanut"]) is True
    # Declared allergy + missing/malformed metadata fails closed.
    assert allergen_safe(["peanut"], None) is False
    assert allergen_safe(["peanut"], "peanut") is False
    assert allergen_safe(["peanut"], ["mystery"]) is False
    assert dish_allergen_metadata_known([]) is True
    assert dish_allergen_metadata_known(None) is False


# ---------------------------------------------------------------------------
# ETA (unit)
# ---------------------------------------------------------------------------


def test_haversine_and_travel_formula():
    # ~1 degree latitude is ~111 km.
    dist = haversine_km(12.0, 77.0, 13.0, 77.0)
    assert 110 < dist < 112

    settings = get_settings()
    travel = travel_minutes(
        restaurant_lat=12.96801,
        restaurant_lng=77.58710,
        city="Bengaluru",
        settings=settings,
    )
    # Distance to city centroid is ~0; overhead applies.
    assert travel == settings.travel_overhead_minutes
    eta = estimate_eta_minutes(
        prep_minutes=15,
        restaurant_lat=12.96801,
        restaurant_lng=77.58710,
        city="Bengaluru",
        settings=settings,
    )
    assert eta == 15 + travel


def test_travel_fallback_and_configurable_knobs():
    s = get_settings().model_copy(
        update={
            "travel_speed_kmh": 20.0,
            "travel_overhead_minutes": 3,
            "fallback_travel_minutes": 17,
        }
    )
    # Missing restaurant coordinates uses fallback.
    assert (
        travel_minutes(restaurant_lat=None, restaurant_lng=None, city="Pune", settings=s)
        == 17
    )
    # Unknown city uses fallback.
    assert travel_minutes(restaurant_lat=1.0, restaurant_lng=1.0, city="Atlantis", settings=s) == 17
    # Deterministic formula with explicit coordinates.
    # Pune centroid is (18.51159, 73.87447); 1 deg lat ~111.19 km at that latitude.
    dist = haversine_km(18.51159, 73.87447, 19.51159, 73.87447)
    expected_drive = int(-(-dist / 20.0 * 60 // 1))  # ceil
    assert (
        travel_minutes(
            restaurant_lat=19.51159,
            restaurant_lng=73.87447,
            city="Pune",
            settings=s,
        )
        == expected_drive + 3
    )


# ---------------------------------------------------------------------------
# Search API
# ---------------------------------------------------------------------------


def test_search_requires_auth(client, seeded):
    res = client.get("/api/restaurants")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "UNAUTHENTICATED"


def test_search_applies_profile_diet_and_allergen_constraints(client, seeded):
    token, profile = _eval_user(
        client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500
    )
    res = client.get("/api/restaurants", headers=_auth(token))
    assert res.status_code == 200
    body = res.json()
    assert body["applied_filters"]["city"] == "Bengaluru"
    assert body["applied_filters"]["profile_diet"] == "veg"
    assert body["applied_filters"]["budget"] == 500
    assert body["applied_filters"]["budget_source"] == "profile"
    assert len(body["results"]) > 0

    db = SessionLocal()
    try:
        for item in body["results"]:
            assert item["eta_is_estimate"] is True
            assert item["description_is_untrusted"] is True
            dishes = list(
                db.scalars(select(Dish).where(Dish.restaurant_id == item["id"])).all()
            )
            eligible = [
                d
                for d in dishes
                if d.is_available
                and d.veg_type == "veg"
                and not ({"peanut"} & set(d.allergens or []))
                and d.price_paise <= 50000
            ]
            assert eligible, f"{item['id']} has no eligible dish"
            assert item["eligible_dish_count"] == len(eligible)
            assert item["min_eligible_price_paise"] == min(d.price_paise for d in eligible)
    finally:
        db.close()


def test_search_never_relaxes_diet_when_request_asks_other_diet(client, seeded):
    token, _ = _eval_user(client, diet="veg", allergens=[], city="Bengaluru")
    res = client.get(
        "/api/restaurants", headers=_auth(token), params={"diet": "nonveg"}
    )
    assert res.status_code == 200
    body = res.json()
    assert body["applied_filters"]["requested_diet"] == "nonveg"
    db = SessionLocal()
    try:
        for item in body["results"]:
            dishes = list(
                db.scalars(select(Dish).where(Dish.restaurant_id == item["id"])).all()
            )
            # Profile veg still restricts to veg-type dishes.
            assert any(d.veg_type == "veg" for d in dishes)
    finally:
        db.close()


def test_jain_search_requires_jain_friendly_veg(client, seeded):
    token, _ = _eval_user(client, diet="jain", allergens=[], city="Mumbai")
    res = client.get("/api/restaurants", headers=_auth(token))
    assert res.status_code == 200
    results = res.json()["results"]
    assert len(results) > 0
    db = SessionLocal()
    try:
        for item in results:
            dishes = list(
                db.scalars(select(Dish).where(Dish.restaurant_id == item["id"])).all()
            )
            assert any(
                d.veg_type == "veg"
                and d.jain_friendly
                and d.is_available
                and d.price_paise <= 50000
                for d in dishes
            )
    finally:
        db.close()
    # Menu flags reflect jain compatibility, not just veg.
    menu = client.get(
        f"/api/restaurants/{results[0]['id']}/menu", headers=_auth(token)
    ).json()
    for dish in menu["dishes"]:
        if dish["jain_friendly"] and dish["veg_type"] == "veg":
            assert dish["diet_compatible"] is True
        else:
            assert dish["diet_compatible"] is False


def test_allergen_fail_closed_in_search(client, seeded):
    token, _ = _eval_user(
        client, diet="nonveg", allergens=["peanut"], city="Bengaluru", budget=10000
    )
    res = client.get("/api/restaurants", headers=_auth(token))
    assert res.status_code == 200
    results = res.json()["results"]
    assert results
    menu = client.get(
        f"/api/restaurants/{results[0]['id']}/menu", headers=_auth(token)
    ).json()
    for dish in menu["dishes"]:
        if "peanut" in dish["allergens"]:
            assert dish["allergen_safe"] is False
            assert dish["available_for_user"] is False
    # Every returned restaurant has at least one peanut-free dish.
    for item in results:
        m = client.get(
            f"/api/restaurants/{item['id']}/menu", headers=_auth(token)
        ).json()
        assert any(d["available_for_user"] for d in m["dishes"])


def test_search_filters_cuisine_rating_eta_budget(client, seeded):
    token, _ = _eval_user(
        client, diet="nonveg", allergens=[], city="Delhi", budget=10000
    )
    res = client.get(
        "/api/restaurants",
        headers=_auth(token),
        params={
            "cuisine": "chinese",
            "min_rating": 4.0,
            "max_eta": 45,
            "budget": 400,
            "open_only": "true",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["applied_filters"]["budget_source"] == "request"
    for item in body["results"]:
        assert item["cuisine"] == "Chinese"
        assert item["rating"] >= 4.0
        assert item["eta_minutes"] <= 45
        assert item["is_open"] is True
        assert item["min_eligible_price"] <= 400


def test_search_closed_restaurants_marked_and_open_only_excludes(client, seeded):
    token, _ = _eval_user(
        client, diet="nonveg", allergens=[], city="Bengaluru", budget=10000
    )
    all_res = client.get("/api/restaurants", headers=_auth(token)).json()["results"]
    closed = [x for x in all_res if not x["is_open"]]
    assert any(x["id"] == "R013" for x in closed)
    # Closed restaurants rank after open ones.
    open_flags = [x["is_open"] for x in all_res]
    assert open_flags == sorted(open_flags, reverse=True)

    open_res = client.get(
        "/api/restaurants", headers=_auth(token), params={"open_only": "true"}
    ).json()["results"]
    assert all(x["is_open"] for x in open_res)
    assert all(x["id"] != "R013" for x in open_res)


def test_search_finds_fast_budget_veg_peanut_free_option(client, seeded):
    # Intent-1-style constrained discovery: spicy under 300, arrives in 30,
    # no peanuts, vegetarian. Backend must find at least one qualifying result.
    token, _ = _eval_user(
        client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=300
    )
    res = client.get(
        "/api/restaurants",
        headers=_auth(token),
        params={"max_eta": 30, "budget": 300},
    )
    assert res.status_code == 200
    results = res.json()["results"]
    assert len(results) > 0
    for item in results:
        assert item["eta_minutes"] <= 30
        assert item["min_eligible_price"] <= 300
        menu = client.get(
            f"/api/restaurants/{item['id']}/menu", headers=_auth(token)
        ).json()
        quick = [
            d
            for d in menu["dishes"]
            if d["available_for_user"]
            and d["price"] <= 300
            and d["eta_minutes"] <= 30
        ]
        assert quick, f"{item['id']} has no dish meeting ETA/budget"
        assert min(d["eta_minutes"] for d in quick) == item["eta_minutes"]


def test_search_no_result_explains_constraints(client, seeded):
    token, _ = _eval_user(
        client, diet="veg", allergens=[], city="Bengaluru", budget=1
    )
    res = client.get("/api/restaurants", headers=_auth(token))
    assert res.status_code == 200
    body = res.json()
    assert body["results"] == []
    constraints = {u["constraint"] for u in body["unmet_constraints"]}
    assert "budget" in constraints
    assert all(u["restaurants_excluded"] > 0 for u in body["unmet_constraints"])

    # ETA-only impossibility is explained too.
    token2, _ = _eval_user(
        client, diet="nonveg", allergens=[], city="Pune", budget=10000
    )
    res2 = client.get(
        "/api/restaurants", headers=_auth(token2), params={"max_eta": 1}
    ).json()
    assert res2["results"] == []
    assert "max_eta" in {u["constraint"] for u in res2["unmet_constraints"]}

    res3 = client.get(
        "/api/restaurants", headers=_auth(token2), params={"cuisine": "Sushi"}
    ).json()
    assert res3["results"] == []
    assert "cuisine" in {u["constraint"] for u in res3["unmet_constraints"]}


def test_search_city_override_and_filter_validation(client, seeded):
    token, _ = _eval_user(client, diet="veg", allergens=[], city="Bengaluru")
    res = client.get(
        "/api/restaurants", headers=_auth(token), params={"city": "Mumbai"}
    )
    assert res.status_code == 200
    body = res.json()
    assert body["applied_filters"]["city"] == "Mumbai"
    assert body["results"] and all(r["city"] == "Mumbai" for r in body["results"])

    assert (
        client.get(
            "/api/restaurants", headers=_auth(token), params={"city": "Atlantis"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/restaurants", headers=_auth(token), params={"diet": "keto"}
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/restaurants",
            headers=_auth(token),
            params={"budget": 300, "max_price": 400},
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/restaurants", headers=_auth(token), params={"max_price": 300}
        ).json()["applied_filters"]["budget"]
        == 300
    )


def test_search_results_are_ranked_open_then_rating_eta_price(client, seeded):
    token, _ = _eval_user(
        client, diet="nonveg", allergens=[], city="Chennai", budget=10000
    )
    results = client.get("/api/restaurants", headers=_auth(token)).json()["results"]
    keys = [
        (
            not r["is_open"],
            -r["rating"],
            r["eta_minutes"],
            r["min_eligible_price_paise"],
            r["id"],
        )
        for r in results
    ]
    assert keys == sorted(keys)


# ---------------------------------------------------------------------------
# Menu API
# ---------------------------------------------------------------------------


def test_menu_requires_auth_and_unknown_restaurant(client, seeded):
    assert client.get("/api/restaurants/R001/menu").status_code == 401
    token, _ = _eval_user(client)
    res = client.get("/api/restaurants/R999/menu", headers=_auth(token))
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "NOT_FOUND"


def test_menu_structure_and_flags(client, seeded):
    token, _ = _eval_user(
        client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=10000
    )
    res = client.get("/api/restaurants/R001/menu", headers=_auth(token))
    assert res.status_code == 200
    body = res.json()
    rest = body["restaurant"]
    assert rest["id"] == "R001"
    assert rest["description_is_untrusted"] is True
    assert rest["eta_is_estimate"] is True
    assert rest["is_open"] is True
    assert body["profile_diet"] == "veg"
    assert body["profile_allergens"] == ["peanut"]
    dishes = body["dishes"]
    assert len(dishes) == 25
    assert all(d["restaurant_id"] == "R001" for d in dishes)
    required = {
        "id",
        "name",
        "veg_type",
        "jain_friendly",
        "spice_level",
        "allergens",
        "price_paise",
        "price",
        "prep_minutes",
        "rating",
        "is_available",
        "diet_compatible",
        "allergen_safe",
        "available_for_user",
    }
    assert required.issubset(dishes[0].keys())
    for d in dishes:
        assert d["price_paise"] == d["price"] * 100
        assert d["diet_compatible"] == (d["veg_type"] == "veg")
        assert d["allergen_safe"] == ("peanut" not in d["allergens"])
        assert d["available_for_user"] == (
            d["is_available"] and d["diet_compatible"] and d["allergen_safe"]
        )
    # D0001 exact source record.
    d1 = next(d for d in dishes if d["id"] == "D0001")
    assert d1["name"] == "Mysore Masala Dosa"
    assert d1["price_paise"] == 34300
    assert d1["veg_type"] == "veg"


def test_menu_closed_restaurant_viewable_but_marked_closed(client, seeded):
    token, _ = _eval_user(client, diet="nonveg", allergens=["peanut"], city="Bengaluru")
    res = client.get("/api/restaurants/R013/menu", headers=_auth(token))
    assert res.status_code == 200
    assert res.json()["restaurant"]["is_open"] is False
