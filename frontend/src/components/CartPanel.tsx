import React, { useEffect, useState } from "react";
import { api, ApiClientError, formatRupees } from "../api";
import type { CartOut, OrderOut, OrderPreview } from "../types";

interface CartPanelProps {
  token: string;
  cart: CartOut | null;
  preview: OrderPreview | null;
  onCartChange: (cart: CartOut) => void;
  onPreviewChange: (preview: OrderPreview | null) => void;
  onOrderPlaced: (order: OrderOut) => void;
}

export const CartPanel: React.FC<CartPanelProps> = ({
  token,
  cart,
  preview,
  onCartChange,
  onPreviewChange,
  onOrderPlaced,
}) => {
  const [notes, setNotes] = useState("");
  const [highValueAck, setHighValueAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pulsing, setPulsing] = useState(false);

  useEffect(() => {
    if (preview?.notes) {
      setNotes(preview.notes);
    }
  }, [preview?.confirmation_id, preview?.notes]);

  useEffect(() => {
    if (!cart || cart.items.length === 0) return;
    setPulsing(true);
    const t = window.setTimeout(() => setPulsing(false), 650);
    return () => window.clearTimeout(t);
  }, [cart?.version, cart?.items.length]);

  const handleQty = async (itemId: string, newQty: number) => {
    setBusy(true);
    setError(null);
    try {
      const updated =
        newQty <= 0
          ? await api.removeCartItem(token, itemId)
          : await api.updateCartItem(token, itemId, newQty);
      onCartChange(updated);
      onPreviewChange(null);
      setHighValueAck(false);
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Failed to update cart."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleClear = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.clearCart(token);
      const fresh = await api.getCart(token);
      onCartChange(fresh);
      onPreviewChange(null);
      setHighValueAck(false);
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Failed to clear cart."
      );
    } finally {
      setBusy(false);
    }
  };

  const handlePreview = async () => {
    setBusy(true);
    setError(null);
    try {
      const prev = await api.previewOrder(token, notes);
      onPreviewChange(prev);
      setHighValueAck(false);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Preview failed."
      );
    } finally {
      setBusy(false);
    }
  };

  const handlePlaceOrder = async () => {
    if (!preview) return;
    setBusy(true);
    setError(null);
    try {
      let activePreview = preview;
      const trimmedNotes = notes.trim();
      if (trimmedNotes !== (preview.notes ?? "").trim()) {
        activePreview = await api.previewOrder(token, trimmedNotes || undefined);
        onPreviewChange(activePreview);
      }
      const order = await api.placeOrder(
        token,
        activePreview.confirmation_id,
        activePreview.requires_high_value_confirmation ? highValueAck : false
      );
      onPreviewChange(null);
      setHighValueAck(false);
      setNotes("");
      onOrderPlaced(order);
      const freshCart = await api.getCart(token);
      onCartChange(freshCart);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Order placement failed."
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className={`cart-panel ${pulsing ? "cart-pulsing" : ""}`}>
      <div className="panel-header">
        <h2>Live Cart {cart && cart.items.length > 0 ? `(${cart.items.reduce((s, i) => s + i.quantity, 0)})` : ""}</h2>
        {cart && cart.items.length > 0 && (
          <button
            type="button"
            className="btn-link"
            onClick={handleClear}
            disabled={busy}
          >
            Clear
          </button>
        )}
      </div>

      {error && <div className="alert error">{error}</div>}

      {!cart || cart.items.length === 0 ? (
        <div className="empty-cart-box">
          <div className="empty-cart-icon" aria-hidden="true">
            🍽️
          </div>
          <strong>Your plate is waiting</strong>
          <p className="muted small">
            Pick a craving in Genie Concierge or browse menus to build your
            order.
          </p>
        </div>
      ) : (
        <>
          {cart.restaurant && (
            <div className="cart-restaurant">
              <strong>{cart.restaurant.name}</strong>
              <span
                className={
                  cart.restaurant.is_open ? "badge open" : "badge closed"
                }
              >
                {cart.restaurant.is_open ? "Open" : "Closed"}
              </span>
            </div>
          )}

          <ul className="cart-items">
            {cart.items.map((item) => (
              <li key={item.id} className="cart-item">
                <div>
                  <div className="cart-item-name">{item.name}</div>
                  <div className="muted small">
                    {formatRupees(item.unit_price_paise)} each •{" "}
                    {item.veg_type}
                    {item.allergens.length > 0
                      ? ` • allergens: ${item.allergens.join(", ")}`
                      : ""}
                  </div>
                </div>
                <div className="qty-controls">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleQty(item.id, item.quantity - 1)}
                  >
                    −
                  </button>
                  <span>{item.quantity}</span>
                  <button
                    type="button"
                    disabled={busy || item.quantity >= 20}
                    onClick={() => handleQty(item.id, item.quantity + 1)}
                  >
                    +
                  </button>
                  <strong className="line-total">
                    {formatRupees(item.line_total_paise)}
                  </strong>
                </div>
              </li>
            ))}
          </ul>

          <div className="cart-totals">
            <div className="total-row">
              <span>Subtotal</span>
              <span>{formatRupees(cart.subtotal_paise)}</span>
            </div>
            {cart.fees_paise > 0 && (
              <div className="total-row">
                <span>Fees</span>
                <span>{formatRupees(cart.fees_paise)}</span>
              </div>
            )}
            <div className="total-row grand">
              <span>Total</span>
              <span>{formatRupees(cart.total_paise)}</span>
            </div>
            {cart.eta_minutes !== null && (
              <div className="muted small">
                Estimated delivery: ~{cart.eta_minutes} mins (estimate, not
                guaranteed)
              </div>
            )}
            {cart.profile_budget_exceeded && (
              <div className="alert warn">
                Exceeds your saved default budget of{" "}
                {formatRupees(cart.profile_budget_paise ?? 0)}.
              </div>
            )}
          </div>

          {!preview ? (
            <div className="preview-actions">
              <input
                type="text"
                placeholder="Order notes (optional)"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
              <button
                type="button"
                className="btn-primary"
                disabled={busy || cart.is_open === false}
                onClick={handlePreview}
              >
                {busy ? "Validating..." : "Preview Order"}
              </button>
            </div>
          ) : (
            <div className="preview-card">
              <div className="preview-title">Order Preview Ready</div>
              <div className="muted small">
                Confirmation expires:{" "}
                {new Date(preview.expires_at).toLocaleTimeString()}
              </div>
              <div className="preview-total">
                Final Total: <strong>{formatRupees(preview.total_paise)}</strong>
              </div>
              <label className="notes-field">
                <span className="muted small">
                  Additional instructions (optional)
                </span>
                <input
                  type="text"
                  maxLength={500}
                  placeholder="e.g. Less spicy, leave at door, no cutlery..."
                  value={notes}
                  disabled={busy}
                  onChange={(e) => setNotes(e.target.value)}
                />
              </label>

              {preview.requires_high_value_confirmation && (
                <label className="hv-confirm">
                  <input
                    type="checkbox"
                    checked={highValueAck}
                    onChange={(e) => setHighValueAck(e.target.checked)}
                  />
                  <span>
                    I explicitly confirm placing this high-value order above
                    ₹2,000.
                  </span>
                </label>
              )}

              <button
                type="button"
                className="btn-confirm"
                disabled={
                  busy ||
                  (preview.requires_high_value_confirmation && !highValueAck)
                }
                onClick={handlePlaceOrder}
              >
                {busy ? "Placing..." : "Confirm & Place Order"}
              </button>
            </div>
          )}
        </>
      )}
    </aside>
  );
};
