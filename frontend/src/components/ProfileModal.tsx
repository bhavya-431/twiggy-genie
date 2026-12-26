import React, { useState } from "react";
import { api, ApiClientError } from "../api";
import { ALLERGENS, CITIES, DIETS, type Diet, type UserProfile } from "../types";

interface ProfileModalProps {
  token: string;
  profile: UserProfile;
  onUpdated: (profile: UserProfile) => void;
  onClose: () => void;
}

export const ProfileModal: React.FC<ProfileModalProps> = ({
  token,
  profile,
  onUpdated,
  onClose,
}) => {
  const [displayName, setDisplayName] = useState(profile.display_name);
  const [address, setAddress] = useState(profile.address ?? "");
  const [city, setCity] = useState(profile.city);
  const [diet, setDiet] = useState<Diet>(profile.diet);
  const [allergens, setAllergens] = useState<string[]>(profile.allergens);
  const [budget, setBudget] = useState<number>(profile.default_budget ?? 500);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
    );
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const updated = await api.updateProfile(token, {
        display_name: displayName.trim() || profile.display_name,
        address: address.trim() || null,
        city,
        diet,
        allergens,
        default_budget: budget,
      });
      onUpdated(updated);
      onClose();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Failed to update profile."
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h2>Profile &amp; Safety Preferences</h2>
          <button type="button" className="btn-ghost" onClick={onClose}>
            ✕
          </button>
        </div>
        <form onSubmit={handleSave} className="auth-form">
          <div className="grid-2">
            <label>
              Display Name
              <input
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
              />
            </label>
            <label>
              Delivery Address
              <input
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
              />
            </label>
          </div>
          <div className="grid-3">
            <label>
              City
              <select value={city} onChange={(e) => setCity(e.target.value)}>
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Diet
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
              Budget (₹)
              <input
                type="number"
                min={1}
                value={budget}
                onChange={(e) => setBudget(Number(e.target.value))}
              />
            </label>
          </div>
          <div className="field-group">
            <span className="field-label">Allergens</span>
            <div className="chip-grid">
              {ALLERGENS.map((a) => (
                <button
                  key={a}
                  type="button"
                  className={allergens.includes(a) ? "chip selected" : "chip"}
                  onClick={() => toggleAllergen(a)}
                >
                  {a}
                </button>
              ))}
            </div>
          </div>
          {error && <div className="alert error">{error}</div>}
          <div className="modal-actions">
            <button type="button" className="btn-secondary" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" className="btn-primary" disabled={saving}>
              {saving ? "Saving..." : "Save Profile"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
