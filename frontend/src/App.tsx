import React, { useEffect, useState } from "react";
import { api, formatRupees } from "./api";
import { AuthView } from "./components/AuthView";
import { CartPanel } from "./components/CartPanel";
import { ChatPanel } from "./components/ChatPanel";
import { DiscoverPanel } from "./components/DiscoverPanel";
import { OrdersPanel } from "./components/OrdersPanel";
import { ProfileModal } from "./components/ProfileModal";
import type {
  CartOut,
  ChatMessage,
  OrderOut,
  OrderPreview,
  UserProfile,
} from "./types";

const TOKEN_KEY = "twiggy_genie_token";

export const App: React.FC = () => {
  const [token, setToken] = useState<string | null>(() =>
    localStorage.getItem(TOKEN_KEY)
  );
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [cart, setCart] = useState<CartOut | null>(null);
  const [preview, setPreview] = useState<OrderPreview | null>(null);
  const [activeTab, setActiveTab] = useState<
    "chat" | "discover" | "orders" | "cart"
  >("chat");
  const [showProfile, setShowProfile] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [ordersRefresh, setOrdersRefresh] = useState(0);
  const [recentOrder, setRecentOrder] = useState<OrderOut | null>(null);
  const [toast, setToast] = useState<{ id: number; icon: string; text: string } | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const showToast = (icon: string, text: string) => {
    const id = Date.now();
    setToast({ id, icon, text });
    window.setTimeout(() => {
      setToast((prev) => (prev?.id === id ? null : prev));
    }, 2600);
  };

  useEffect(() => {
    if (!token) {
      setProfile(null);
      setCart(null);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const [prof, currentCart] = await Promise.all([
          api.getProfile(token),
          api.getCart(token),
        ]);
        if (!cancelled) {
          setProfile(prof);
          setCart(currentCart);
          setAuthError(null);
        }
      } catch {
        if (!cancelled) {
          localStorage.removeItem(TOKEN_KEY);
          setToken(null);
          setAuthError("Session expired. Please sign in again.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token]);

  const handleAuthenticated = (newToken: string) => {
    localStorage.setItem(TOKEN_KEY, newToken);
    setToken(newToken);
    setMessages([]);
    setSessionId(null);
    setPreview(null);
  };

  const handleLogout = async () => {
    if (token) {
      try {
        await api.logout(token);
      } catch {
        // Ignore network error on logout
      }
    }
    localStorage.removeItem(TOKEN_KEY);
    setToken(null);
    setProfile(null);
    setCart(null);
    setPreview(null);
    setMessages([]);
    setSessionId(null);
  };

  const handleOrderPlaced = (order: OrderOut) => {
    setOrdersRefresh((n) => n + 1);
    if (order.status === "PLACED") {
      setRecentOrder(order);
    }
  };

  if (!token || !profile) {
    return (
      <div>
        {authError && <div className="alert error top-banner">{authError}</div>}
        <AuthView onAuthenticated={handleAuthenticated} />
      </div>
    );
  }

  const cartCount =
    cart?.items.reduce((acc, item) => acc + item.quantity, 0) ?? 0;

  return (
    <div className="app-shell">
      <div className="ambient-aroma" aria-hidden="true">
        <span className="aroma-wisp w1" />
        <span className="aroma-wisp w2" />
        <span className="aroma-wisp w3" />
        <span className="aroma-wisp w4" />
        <span className="food-orb o1">🍛</span>
        <span className="food-orb o2">🌿</span>
        <span className="food-orb o3">🌶️</span>
      </div>
      <header className="app-header">
        <div className="header-left">
          <span className="brand-logo">Twiggy Genie</span>
          <span className="pill city">{profile.city}</span>
          <span className="pill diet">{profile.diet}</span>
          {profile.allergens.length > 0 && (
            <span className="pill allergen">
              No {profile.allergens.join(", ")}
            </span>
          )}
        </div>
        <div className="header-right">
          <span className="conn-dot" title="Connected to Twiggy Commerce + MCP">
            ● Connected
          </span>
          <button
            type="button"
            className="btn-secondary small"
            onClick={() => setShowProfile(true)}
          >
            {profile.display_name} • Profile
          </button>
          <button
            type="button"
            className="btn-ghost small"
            onClick={handleLogout}
          >
            Log out
          </button>
        </div>
      </header>

      <nav className="app-nav">
        <button
          type="button"
          className={activeTab === "chat" ? "nav-btn active" : "nav-btn"}
          onClick={() => setActiveTab("chat")}
        >
          Genie Chat
        </button>
        <button
          type="button"
          className={activeTab === "discover" ? "nav-btn active" : "nav-btn"}
          onClick={() => setActiveTab("discover")}
        >
          Discover &amp; Menus
        </button>
        <button
          type="button"
          className={activeTab === "orders" ? "nav-btn active" : "nav-btn"}
          onClick={() => setActiveTab("orders")}
        >
          Orders
        </button>
        <button
          type="button"
          className={
            activeTab === "cart"
              ? "nav-btn active mobile-only"
              : "nav-btn mobile-only"
          }
          onClick={() => setActiveTab("cart")}
        >
          Cart ({cartCount})
        </button>
      </nav>

      <main className="app-main">
        <section className="workspace-pane">
          {activeTab === "chat" && (
            <ChatPanel
              token={token}
              city={profile.city}
              sessionId={sessionId}
              messages={messages}
              onSessionId={setSessionId}
              onMessagesChange={setMessages}
              onClearChat={() => {
                setMessages([]);
                setSessionId(null);
              }}
              onCartUpdate={(c) => {
                setCart(c);
                setPreview(null);
                if (c.items.length > 0) {
                  showToast("🛒", `Cart updated (${c.items.length} item${c.items.length > 1 ? "s" : ""})`);
                }
              }}
              onPreviewUpdate={setPreview}
              onOrderUpdate={(o) => handleOrderPlaced(o)}
            />
          )}
          {activeTab === "discover" && (
            <DiscoverPanel
              token={token}
              defaultCity={profile.city}
              onCartUpdate={(c, addedLabel, icon) => {
                setCart(c);
                setPreview(null);
                if (addedLabel) {
                  showToast(icon ?? "🍽️", `Added ${addedLabel} to Live Cart`);
                }
              }}
            />
          )}
          {activeTab === "orders" && (
            <OrdersPanel token={token} refreshSignal={ordersRefresh} />
          )}
          {activeTab === "cart" && (
            <div className="mobile-only">
              <CartPanel
                token={token}
                cart={cart}
                preview={preview}
                onCartChange={setCart}
                onPreviewChange={setPreview}
                onOrderPlaced={handleOrderPlaced}
              />
            </div>
          )}
        </section>

        <div className="desktop-cart-pane">
          <CartPanel
            token={token}
            cart={cart}
            preview={preview}
            onCartChange={setCart}
            onPreviewChange={setPreview}
            onOrderPlaced={handleOrderPlaced}
          />
        </div>
      </main>

      {showProfile && (
        <ProfileModal
          token={token}
          profile={profile}
          onUpdated={setProfile}
          onClose={() => setShowProfile(false)}
        />
      )}

      {toast && (
        <div className="toast-banner" role="status" aria-live="polite">
          <span className="toast-icon">{toast.icon}</span>
          <span>{toast.text}</span>
        </div>
      )}

      {recentOrder && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Order Placed Successfully"
          onClick={() => setRecentOrder(null)}
        >
          <div
            className="modal-card order-popup-card"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="popup-celebrate" aria-hidden="true">
              <span className="celebrate-ring" />
              <div className="popup-check-ring">
                <svg viewBox="0 0 36 36" className="check-svg">
                  <path
                    className="check-path"
                    d="M8 18.5 L15 25 L28 11"
                    fill="none"
                    stroke="#ffffff"
                    strokeWidth="3.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </div>
            </div>
            <h2>Order Placed Successfully!</h2>
            <p className="muted">
              Your order has been confirmed and sent to the kitchen.
            </p>
            <div className="popup-details">
              <div>
                <span>Order ID</span>
                <strong>{recentOrder.id.slice(0, 8)}…</strong>
              </div>
              <div>
                <span>Status</span>
                <span className="badge open">{recentOrder.status}</span>
              </div>
              <div>
                <span>Total Paid</span>
                <strong>{formatRupees(recentOrder.total_paise)}</strong>
              </div>
              <div>
                <span>Estimated Delivery</span>
                <strong>~{recentOrder.eta_minutes} mins (est.)</strong>
              </div>
            </div>
            <div className="popup-actions">
              <button
                type="button"
                className="btn-secondary"
                onClick={() => setRecentOrder(null)}
              >
                Continue Browsing
              </button>
              <button
                type="button"
                className="btn-primary"
                onClick={() => {
                  setActiveTab("orders");
                  setRecentOrder(null);
                }}
              >
                Track Live Order →
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
