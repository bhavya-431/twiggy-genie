from uuid import uuid4

import pytest


def _unique_email(prefix: str = "user") -> str:
    return f"{prefix}+{uuid4().hex[:10]}@example.com"


def _signup(client, **overrides):
    payload = {
        "email": _unique_email(),
        "password": "StrongPass123!",
        "display_name": "Test User",
        "address": "12 MG Road",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "budget": 500,
    }
    payload.update(overrides)
    return client.post("/api/auth/signup", json=payload)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_health(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_signup_login_profile_logout_flow(client):
    email = _unique_email()
    res = _signup(client, email=email)
    assert res.status_code == 201, res.text
    body = res.json()
    token = body["token"]
    user = body["user"]
    assert user["email"] == email
    assert user["city"] == "Bengaluru"
    assert user["diet"] == "veg"
    assert user["allergens"] == ["peanut"]
    assert user["default_budget_paise"] == 50000
    assert user["default_budget"] == 500
    assert "password_hash" not in user
    assert "password" not in user

    # Profile fetch resolves identity from token.
    res = client.get("/api/profile", headers=_auth(token))
    assert res.status_code == 200
    assert res.json()["id"] == user["id"]

    # Profile update is explicit and persisted.
    res = client.patch(
        "/api/profile",
        headers=_auth(token),
        json={
            "city": "Mumbai",
            "diet": "jain",
            "allergens": ["dairy", "gluten"],
            "default_budget": 750,
            "address": "Bandra",
            "display_name": "Asha",
        },
    )
    assert res.status_code == 200, res.text
    updated = res.json()
    assert updated["city"] == "Mumbai"
    assert updated["diet"] == "jain"
    assert updated["allergens"] == ["dairy", "gluten"]
    assert updated["default_budget_paise"] == 75000
    assert updated["address"] == "Bandra"

    # Login works with the same credentials.
    login = client.post(
        "/api/auth/login", json={"email": email, "password": "StrongPass123!"}
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == user["id"]

    # Logout revokes this token but a new login token still works.
    logout = client.post("/api/auth/logout", headers=_auth(token))
    assert logout.status_code == 200
    assert client.get("/api/profile", headers=_auth(token)).status_code == 401
    fresh = login.json()["token"]
    assert client.get("/api/profile", headers=_auth(fresh)).status_code == 200


def test_signup_rejects_duplicate_email(client):
    email = _unique_email("dup")
    assert _signup(client, email=email).status_code == 201
    res = _signup(client, email=email)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_login_rejects_bad_password(client):
    email = _unique_email("badpw")
    _signup(client, email=email)
    res = client.post("/api/auth/login", json={"email": email, "password": "wrongpass"})
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "UNAUTHENTICATED"


def test_signup_validation_errors(client):
    assert _signup(client, city="Atlantis").status_code == 422
    assert _signup(client, diet="keto").status_code == 422
    assert _signup(client, allergens=["unicorn"]).status_code == 422
    assert _signup(client, allergens="peanut").status_code == 422
    assert _signup(client, budget=0).status_code == 422
    assert _signup(client, budget=-5).status_code == 422
    assert _signup(client, password="short").status_code == 422
    assert _signup(client, email="not-an-email").status_code == 422


def test_protected_endpoints_require_valid_token(client):
    assert client.get("/api/profile").status_code == 401
    assert client.get("/api/profile", headers={"Authorization": "Bearer bad"}).status_code == 401
    assert client.post("/api/auth/logout").status_code == 401
    assert client.get("/api/profile", headers={"Authorization": "Basic abc"}).status_code == 401


def test_user_cannot_update_another_users_profile(client):
    a = _signup(client).json()
    b = _signup(client).json()
    res = client.patch(
        "/api/profile",
        headers=_auth(a["token"]),
        json={"city": "Pune"},
    )
    assert res.status_code == 200
    # B's profile is unchanged and B cannot be addressed via body ids.
    b_profile = client.get("/api/profile", headers=_auth(b["token"])).json()
    assert b_profile["city"] == "Bengaluru"
    assert b_profile["id"] == b["user"]["id"]
    assert res.json()["id"] == a["user"]["id"]
    # Attempt to smuggle an id in the body is rejected by schema.
    bad = client.patch(
        "/api/profile",
        headers=_auth(b["token"]),
        json={"id": a["user"]["id"], "city": "Pune"},
    )
    assert bad.status_code == 422


@pytest.mark.parametrize(
    "diet,allergens,city,budget,expected_budget_paise",
    [
        ("veg", ["peanut"], "Hyderabad", 500, 50000),
        ("jain", [], "Mumbai", 300, 30000),
        ("eggetarian", ["dairy", "gluten"], "Delhi", 800, 80000),
        ("nonveg", ["shellfish"], "Chennai", 1200, 120000),
    ],
)
def test_eval_token_exact_contract(client, diet, allergens, city, budget, expected_budget_paise):
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens, "city": city, "budget": budget},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body.keys()) == {"token"}
    token = body["token"]
    profile = client.get("/api/profile", headers=_auth(token))
    assert profile.status_code == 200
    user = profile.json()
    assert user["diet"] == diet
    assert user["allergens"] == allergens
    assert user["city"] == city
    assert user["default_budget_paise"] == expected_budget_paise
    assert user["is_eval_user"] is True
    assert user["email"] is None or user["email"].startswith("eval+")
    assert user["id"]


def test_eval_token_creates_fresh_user_each_call(client):
    payload = {"diet": "veg", "allergens": [], "city": "Pune", "budget": 250}
    a = client.post("/api/eval/token", json=payload).json()["token"]
    b = client.post("/api/eval/token", json=payload).json()["token"]
    pa = client.get("/api/profile", headers=_auth(a)).json()
    pb = client.get("/api/profile", headers=_auth(b)).json()
    assert pa["id"] != pb["id"]
    assert pa["diet"] == pb["diet"] == "veg"


@pytest.mark.parametrize(
    "payload",
    [
        {"diet": "keto", "allergens": [], "city": "Pune", "budget": 250},
        {"diet": "veg", "allergens": "peanut", "city": "Pune", "budget": 250},
        {"diet": "veg", "allergens": ["unicorn"], "city": "Pune", "budget": 250},
        {"diet": "veg", "allergens": [123], "city": "Pune", "budget": 250},
        {"diet": "veg", "allergens": [], "city": "Atlantis", "budget": 250},
        {"diet": "veg", "allergens": [], "city": "Pune", "budget": 0},
        {"diet": "veg", "allergens": [], "city": "Pune", "budget": -1},
        {"diet": "veg", "allergens": [], "city": "Pune", "budget": "250"},
        {"diet": "veg", "allergens": [], "city": "Pune"},
        {"diet": "veg", "city": "Pune", "budget": 250},
    ],
)
def test_eval_token_invalid_inputs_are_4xx(client, payload):
    res = client.post("/api/eval/token", json=payload)
    assert 400 <= res.status_code < 500
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "token" not in res.json()


def test_logout_token_cannot_be_reused_and_does_not_affect_other_tokens(client):
    a = _signup(client).json()
    b = _signup(client).json()
    assert client.post("/api/auth/logout", headers=_auth(a["token"])).status_code == 200
    assert client.get("/api/profile", headers=_auth(a["token"])).status_code == 401
    assert client.get("/api/profile", headers=_auth(b["token"])).status_code == 200
    # Second logout with revoked token is rejected.
    assert client.post("/api/auth/logout", headers=_auth(a["token"])).status_code == 401
