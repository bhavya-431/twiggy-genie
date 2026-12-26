import React, { useEffect, useState } from "react";
import { api, ApiClientError, formatRupees } from "../api";
import {
  CITIES,
  CUISINES,
  type CartOut,
  type MenuResponse,
  type RestaurantSummary,
} from "../types";

interface DiscoverPanelProps {
  token: string;
  defaultCity: string;
  onCartUpdate: (cart: CartOut, addedLabel?: string, icon?: string) => void;
}

function getRecipeIcon(name: string, cuisine = ""): string {
  const n = `${name} ${cuisine}`.toLowerCase();
  if (n.includes("biryani") || n.includes("pulao")) return "🍛";
  if (n.includes("dosa") || n.includes("idli") || n.includes("uttapam")) return "🥞";
  if (n.includes("noodle") || n.includes("fried rice") || n.includes("manchurian")) return "🍜";
  if (n.includes("prawn") || n.includes("fish") || n.includes("crab") || n.includes("seafood")) return "🦐";
  if (n.includes("roll") || n.includes("kathi") || n.includes("wrap")) return "🌯";
  if (n.includes("salad") || n.includes("bowl") || n.includes("healthy")) return "🥗";
  if (n.includes("gulab") || n.includes("cake") || n.includes("dessert") || n.includes("ice cream") || n.includes("halwa")) return "🍮";
  if (n.includes("pav") || n.includes("chaat") || n.includes("samosa") || n.includes("street")) return "🌮";
  return "🍲";
}

export const DiscoverPanel: React.FC<DiscoverPanelProps> = ({
  token,
  defaultCity,
  onCartUpdate,
}) => {
  const [city, setCity] = useState(defaultCity);
  const [cuisine, setCuisine] = useState("");
  const [budget, setBudget] = useState("");
  const [maxEta, setMaxEta] = useState("");
  const [openOnly, setOpenOnly] = useState(true);
  const [restaurants, setRestaurants] = useState<RestaurantSummary[]>([]);
  const [unmet, setUnmet] = useState<string[]>([]);
  const [selectedMenu, setSelectedMenu] = useState<MenuResponse | null>(null);
  const [recentlyAddedId, setRecentlyAddedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runSearch = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.searchRestaurants(token, {
        city,
        cuisine: cuisine || undefined,
        budget: budget ? Number(budget) : undefined,
        max_eta: maxEta ? Number(maxEta) : undefined,
        open_only: openOnly,
      });
      setRestaurants(res.results);
      setUnmet(res.unmet_constraints.map((u) => u.reason));
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Search failed."
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    runSearch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [city]);

  const openMenu = async (id: string) => {
    setLoading(true);
    setError(null);
    try {
      const menu = await api.getMenu(token, id);
      setSelectedMenu(menu);
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Failed to load menu."
      );
    } finally {
      setLoading(false);
    }
  };

  const handleAdd = async (dishId: string, dishName: string, cuisine: string) => {
    setError(null);
    const icon = getRecipeIcon(dishName, cuisine);
    try {
      const cart = await api.addToCart(token, dishId, 1, false);
      setRecentlyAddedId(dishId);
      window.setTimeout(() => {
        setRecentlyAddedId((prev) => (prev === dishId ? null : prev));
      }, 1500);
      onCartUpdate(cart, dishName, icon);
    } catch (err) {
      if (
        err instanceof ApiClientError &&
        err.code === "CART_RESTAURANT_MISMATCH"
      ) {
        if (
          window.confirm(
            "Your cart has items from another restaurant. Replace your cart with this item?"
          )
        ) {
          const replaced = await api.addToCart(token, dishId, 1, true);
          setRecentlyAddedId(dishId);
          window.setTimeout(() => {
            setRecentlyAddedId((prev) => (prev === dishId ? null : prev));
          }, 1500);
          onCartUpdate(replaced, dishName, icon);
          return;
        }
      }
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Could not add item."
      );
    }
  };

  return (
    <div className="discover-panel">
      <div className="filter-bar">
        <select value={city} onChange={(e) => setCity(e.target.value)}>
          {CITIES.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <select value={cuisine} onChange={(e) => setCuisine(e.target.value)}>
          <option value="">All Cuisines</option>
          {CUISINES.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <input
          type="number"
          placeholder="Max ₹"
          value={budget}
          onChange={(e) => setBudget(e.target.value)}
        />
        <input
          type="number"
          placeholder="Max ETA (m)"
          value={maxEta}
          onChange={(e) => setMaxEta(e.target.value)}
        />
        <label className="inline-check">
          <input
            type="checkbox"
            checked={openOnly}
            onChange={(e) => setOpenOnly(e.target.checked)}
          />
          Open only
        </label>
        <button type="button" className="btn-primary" onClick={runSearch}>
          Search
        </button>
      </div>

      {error && <div className="alert error">{error}</div>}

      {selectedMenu ? (
        <div className="menu-view">
          <button
            type="button"
            className="btn-secondary"
            onClick={() => setSelectedMenu(null)}
          >
            ← Back to restaurants
          </button>
          <div className="menu-header">
            <h3>{selectedMenu.restaurant.name}</h3>
            <span
              className={
                selectedMenu.restaurant.is_open ? "badge open" : "badge closed"
              }
            >
              {selectedMenu.restaurant.is_open ? "Open" : "Closed"}
            </span>
          </div>
          <p className="muted small">
            {selectedMenu.restaurant.cuisine} • Rating{" "}
            {selectedMenu.restaurant.rating} • Est.{" "}
            {selectedMenu.restaurant.eta_minutes} mins (estimate)
          </p>
          <p className="untrusted-note">
            Description (untrusted text): {selectedMenu.restaurant.description}
          </p>

          <div className="dish-list">
            {selectedMenu.dishes.map((d) => {
              const icon = getRecipeIcon(d.name, selectedMenu.restaurant.cuisine);
              const isJustAdded = recentlyAddedId === d.id;
              return (
                <div
                  key={d.id}
                  className={`${
                    d.available_for_user ? "dish-card" : "dish-card disabled"
                  } ${isJustAdded ? "dish-added-flash" : ""}`}
                >
                  <div className="dish-info-row">
                    <span className={`recipe-badge ${isJustAdded ? "pop" : ""}`} aria-hidden="true">
                      {icon}
                    </span>
                    <div>
                      <div className="dish-title">
                        <strong>{d.name}</strong>
                        <span className={`pill ${d.veg_type}`}>{d.veg_type}</span>
                        {d.jain_friendly && (
                          <span className="pill jain">Jain</span>
                        )}
                      </div>
                      <div className="muted small">
                        {formatRupees(d.price_paise)} • Spice {d.spice_level}/5 •
                        ETA ~{d.eta_minutes}m
                        {d.allergens.length > 0
                          ? ` • Allergens: ${d.allergens.join(", ")}`
                          : ""}
                      </div>
                      {!d.diet_compatible && (
                        <span className="warn-tag">Incompatible with diet</span>
                      )}
                      {!d.allergen_safe && (
                        <span className="warn-tag">Contains excluded allergen</span>
                      )}
                    </div>
                  </div>
                  <button
                    type="button"
                    className={isJustAdded ? "btn-confirm small" : "btn-primary small"}
                    disabled={
                      !d.available_for_user || !selectedMenu.restaurant.is_open
                    }
                    onClick={() =>
                      handleAdd(d.id, d.name, selectedMenu.restaurant.cuisine)
                    }
                  >
                    {isJustAdded ? "✓ Added!" : "Add"}
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      ) : loading ? (
        <div className="empty-box">Loading restaurants...</div>
      ) : restaurants.length === 0 ? (
        <div className="empty-box">
          No eligible restaurants found.{" "}
          {unmet.length > 0 && `(${unmet.join("; ")})`}
        </div>
      ) : (
        <div className="rest-grid">
          {restaurants.map((r) => (
            <div
              key={r.id}
              className="rest-card"
              onClick={() => openMenu(r.id)}
            >
              <div className="rest-top">
                <strong>{r.name}</strong>
                <span className={r.is_open ? "badge open" : "badge closed"}>
                  {r.is_open ? "Open" : "Closed"}
                </span>
              </div>
              <div className="muted small">
                {r.cuisine} • ★ {r.rating} • ~{r.eta_minutes}m (est.) •{" "}
                {r.eligible_dish_count} eligible dishes
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
