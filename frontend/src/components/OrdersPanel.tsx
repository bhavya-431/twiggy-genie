import React, { useEffect, useState } from "react";
import { api, ApiClientError, formatRupees } from "../api";
import type { OrderOut } from "../types";

interface OrdersPanelProps {
  token: string;
  refreshSignal: number;
}

const LIFECYCLE_STAGES = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

const STAGE_LABELS: Record<string, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for Delivery",
  DELIVERED: "Delivered",
};

export const OrdersPanel: React.FC<OrdersPanelProps> = ({
  token,
  refreshSignal,
}) => {
  const [orders, setOrders] = useState<OrderOut[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadOrders = async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const res = await api.listOrders(token);
      setOrders(res.orders);
    } catch (err) {
      if (!silent) {
        setError(
          err instanceof ApiClientError ? err.message : "Failed to load orders."
        );
      }
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    loadOrders();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshSignal]);

  // Auto-poll active orders every 5s so lifecycle transitions appear live.
  useEffect(() => {
    const hasActive = orders.some(
      (o) => o.status !== "DELIVERED" && o.status !== "CANCELLED"
    );
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      loadOrders(true);
    }, 5000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orders]);

  const handleTrack = async (id: string) => {
    setError(null);
    try {
      const updated = await api.trackOrder(token, id);
      setOrders((prev) => prev.map((o) => (o.id === id ? updated : o)));
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Tracking failed."
      );
    }
  };

  const handleCancel = async (id: string) => {
    setError(null);
    try {
      const cancelled = await api.cancelOrder(token, id, "Cancelled from UI");
      setOrders((prev) => prev.map((o) => (o.id === id ? cancelled : o)));
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Cancellation failed."
      );
    }
  };

  return (
    <div className="orders-panel">
      <div className="panel-header">
        <div>
          <h2>Your Orders &amp; Live Lifecycle</h2>
          <span className="muted small">
            Auto-updates every 5s while an order is active
          </span>
        </div>
        <button type="button" className="btn-link" onClick={() => loadOrders()}>
          Refresh
        </button>
      </div>
      {error && <div className="alert error">{error}</div>}
      {loading && orders.length === 0 ? (
        <div className="empty-box">Loading orders...</div>
      ) : orders.length === 0 ? (
        <div className="empty-box">No orders placed yet.</div>
      ) : (
        <div className="order-list">
          {orders.map((o) => {
            const isCancelled = o.status === "CANCELLED";
            const currentIdx = LIFECYCLE_STAGES.indexOf(
              o.status as (typeof LIFECYCLE_STAGES)[number]
            );

            return (
              <div key={o.id} className="order-card">
                <div className="order-top">
                  <strong>Order {o.id.slice(0, 8)}…</strong>
                  <span
                    className={`badge status-${o.status.toLowerCase()} ${
                      isCancelled ? "closed" : "open"
                    }`}
                  >
                    {o.status}
                  </span>
                </div>

                <div className="eta-highlight">
                  <span>
                    Total: <strong>{formatRupees(o.total_paise)}</strong>
                  </span>
                  <span>
                    ETA: <strong>~{o.eta_minutes} mins</strong> (estimate)
                  </span>
                </div>

                {!isCancelled ? (
                  <div className="lifecycle-stepper" aria-label="Order lifecycle">
                    {LIFECYCLE_STAGES.map((stage, idx) => {
                      const done = currentIdx >= idx;
                      const active = currentIdx === idx;
                      return (
                        <div
                          key={stage}
                          className={`step-node ${done ? "done" : ""} ${
                            active ? "active" : ""
                          }`}
                        >
                          <div className="step-dot">{done ? "✓" : idx + 1}</div>
                          <div className="step-label">
                            {STAGE_LABELS[stage] ?? stage}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="alert error small">
                    Cancelled{o.cancel_reason ? `: ${o.cancel_reason}` : ""}
                  </div>
                )}

                <ul className="order-items">
                  {o.items.map((it) => (
                    <li key={it.dish_id}>
                      {it.name} × {it.quantity} (
                      {formatRupees(it.line_total_paise)})
                    </li>
                  ))}
                </ul>

                <div className="order-history">
                  {o.history.map((h, idx) => (
                    <span key={idx} className="history-chip">
                      {h.status} •{" "}
                      {new Date(h.changed_at).toLocaleTimeString()}
                    </span>
                  ))}
                </div>

                <div className="order-actions">
                  <button
                    type="button"
                    className="btn-secondary small"
                    onClick={() => handleTrack(o.id)}
                  >
                    Refresh Status
                  </button>
                  {(o.status === "PLACED" || o.status === "ACCEPTED") && (
                    <button
                      type="button"
                      className="btn-danger small"
                      onClick={() => handleCancel(o.id)}
                    >
                      Cancel Order
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
