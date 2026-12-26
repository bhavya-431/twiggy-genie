import React, { useState } from "react";
import { api, ApiClientError } from "../api";
import { ALLERGENS, CITIES, DIETS, type Diet } from "../types";

interface AuthViewProps {
  onAuthenticated: (token: string) => void;
}

export const AuthView: React.FC<AuthViewProps> = ({ onAuthenticated }) => {
  const [mode, setMode] = useState<"login" | "signup" | "eval">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("Asha");
  const [address, setAddress] = useState("12 MG Road");
  const [city, setCity] = useState<string>("Bengaluru");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>(["peanut"]);
  const [budget, setBudget] = useState<number>(500);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (item: string) => {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item]
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "login") {
        const res = await api.login({ email, password });
        onAuthenticated(res.token);
      } else if (mode === "signup") {
        const res = await api.signup({
          email,
          password,
          display_name: displayName,
          address,
          city,
          diet,
          allergens,
          budget,
        });
        onAuthenticated(res.token);
      } else {
        const res = await api.evalToken({ diet, allergens, city, budget });
        onAuthenticated(res.token);
      }
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(`${err.code}: ${err.message}`);
      } else {
        setError("Unable to reach the Twiggy backend.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="auth-shell">
      <div className="ambient-aroma" aria-hidden="true">
        <span className="aroma-wisp w1" />
        <span className="aroma-wisp w2" />
        <span className="aroma-wisp w3" />
        <span className="aroma-wisp w4" />
        <span className="food-orb o1">🍛</span>
        <span className="food-orb o2">🌿</span>
        <span className="food-orb o3">🌶️</span>
      </div>
      <div className="auth-layout">
        <div className="auth-hero">
          <div className="brand-badge">Twiggy Genie</div>
          <h1>Order Smarter with AI &amp; MCP</h1>
          <p className="hero-subtitle">
            Discover restaurants across six Indian cities with natural language,
            live server-calculated carts, and strict backend guardrails.
          </p>
          <ul className="hero-highlights">
            <li>
              <span className="hl-icon">✓</span>
              <span>Enforced diet &amp; allergen exclusion</span>
            </li>
            <li>
              <span className="hl-icon">✓</span>
              <span>Explicit preview before every order</span>
            </li>
            <li>
              <span className="hl-icon">✓</span>
              <span>Live order lifecycle &amp; ETA tracking</span>
            </li>
          </ul>
        </div>

        <div className="auth-card">
          <div className="tab-row" role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "login"}
              className={mode === "login" ? "tab active" : "tab"}
              onClick={() => {
                setMode("login");
                setError(null);
              }}
            >
              Log In
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "signup"}
              className={mode === "signup" ? "tab active" : "tab"}
              onClick={() => {
                setMode("signup");
                setError(null);
              }}
            >
              Sign Up
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "eval"}
              className={mode === "eval" ? "tab active" : "tab"}
              onClick={() => {
                setMode("eval");
                setError(null);
              }}
            >
              Quick Demo
            </button>
          </div>

          <form onSubmit={handleSubmit} className="auth-form">
            {mode !== "eval" && (
              <div className="auth-fields">
                <label>
                  <span>Email address</span>
                  <input
                    type="email"
                    required
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                  />
                </label>
                <label>
                  <span>Password</span>
                  <input
                    type="password"
                    required
                    minLength={8}
                    autoComplete={
                      mode === "login" ? "current-password" : "new-password"
                    }
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Minimum 8 characters"
                  />
                </label>
              </div>
            )}

            {mode === "signup" && (
              <div className="grid-2">
                <label>
                  <span>Display Name</span>
                  <input
                    type="text"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="Your name"
                  />
                </label>
                <label>
                  <span>Delivery Address</span>
                  <input
                    type="text"
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder="Street, area"
                  />
                </label>
              </div>
            )}

            {mode !== "login" && (
              <>
                <div className="grid-3">
                  <label>
                    <span>City</span>
                    <select
                      value={city}
                      onChange={(e) => setCity(e.target.value)}
                    >
                      {CITIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span>Diet</span>
                    <select
                      value={diet}
                      onChange={(e) => setDiet(e.target.value as Diet)}
                    >
                      {DIETS.map((d) => (
                        <option key={d} value={d}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span>Budget (₹)</span>
                    <input
                      type="number"
                      min={1}
                      max={100000}
                      value={budget}
                      onChange={(e) => setBudget(Number(e.target.value))}
                    />
                  </label>
                </div>

                <div className="field-group">
                  <span className="field-label">Allergens to Exclude</span>
                  <div className="chip-grid">
                    {ALLERGENS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          className={active ? "chip selected" : "chip"}
                          onClick={() => toggleAllergen(a)}
                        >
                          {active ? `✓ ${a}` : a}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </>
            )}

            {error && <div className="alert error">{error}</div>}

            <button
              type="submit"
              className="btn-primary auth-submit"
              disabled={loading}
            >
              {loading
                ? "Signing in..."
                : mode === "login"
                  ? "Log In to Twiggy Genie"
                  : mode === "signup"
                    ? "Create Account"
                    : "Start Quick Demo Session"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
