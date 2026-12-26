import React, { useRef, useState } from "react";
import { api, ApiClientError, formatRupees } from "../api";
import type {
  CartOut,
  ChatMessage,
  MenuResponse,
  OrderOut,
  OrderPreview,
  RestaurantSummary,
  ToolTraceItem,
} from "../types";

interface ChatPanelProps {
  token: string;
  city: string;
  sessionId: string | null;
  messages: ChatMessage[];
  onSessionId: (sid: string) => void;
  onMessagesChange: React.Dispatch<React.SetStateAction<ChatMessage[]>>;
  onClearChat: () => void;
  onCartUpdate: (cart: CartOut) => void;
  onPreviewUpdate: (preview: OrderPreview | null) => void;
  onOrderUpdate: (order: OrderOut) => void;
}

const FOOD_SUGGESTIONS = [
  {
    icon: "🍛",
    title: "Royal Biryani",
    subtitle: "Fragrant & spiced",
    prompt: "Order biryani under ₹350",
    tone: "biryani",
    cuisine: "Biryani",
  },
  {
    icon: "🥞",
    title: "South Indian",
    subtitle: "Crispy dosa & idli",
    prompt: "Order south indian food under ₹350",
    tone: "south",
    cuisine: "South Indian",
  },
  {
    icon: "🍜",
    title: "Wok & Noodles",
    subtitle: "Hot Chinese bowls",
    prompt: "Order chinese food under ₹300",
    tone: "chinese",
    cuisine: "Chinese",
  },
  {
    icon: "🍲",
    title: "North Indian",
    subtitle: "Rich curries & naan",
    prompt: "Order north indian meal under ₹350",
    tone: "north",
    cuisine: "North Indian",
  },
  {
    icon: "🥗",
    title: "Fresh & Healthy",
    subtitle: "Light & nutritious",
    prompt: "Order healthy food under ₹300",
    tone: "healthy",
    cuisine: "Healthy",
  },
  {
    icon: "🦐",
    title: "Coastal Seafood",
    subtitle: "Fresh catch & curry",
    prompt: "Order seafood under ₹400",
    tone: "seafood",
    cuisine: "Seafood",
  },
  {
    icon: "🍮",
    title: "Sweet Cravings",
    subtitle: "Warm desserts",
    prompt: "Order a dessert under ₹150",
    tone: "dessert",
    cuisine: "Desserts",
  },
  {
    icon: "🌮",
    title: "Street Chaat",
    subtitle: "Tangy & crispy",
    prompt: "Order street food under ₹200",
    tone: "street",
    cuisine: "Street Food",
  },
];

const CITY_CUISINES: Record<string, string[]> = {
  Bengaluru: ["Chinese", "Desserts", "North Indian", "South Indian", "Street Food"],
  Chennai: ["Biryani", "Chinese", "Healthy", "Seafood", "South Indian"],
  Delhi: ["Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "Street Food"],
  Hyderabad: ["Biryani", "Healthy", "Seafood", "South Indian"],
  Mumbai: ["Biryani", "Chinese", "Healthy", "Seafood", "South Indian", "Street Food"],
  Pune: ["Chinese", "Desserts", "North Indian", "South Indian", "Street Food"],
};

const QUICK_ACTIONS = [
  "Give me menu",
  "Show my cart",
  "Make it two",
  "Where is my order?",
];

export const ChatPanel: React.FC<ChatPanelProps> = ({
  token,
  city,
  sessionId,
  messages,
  onSessionId,
  onMessagesChange,
  onClearChat,
  onCartUpdate,
  onPreviewUpdate,
  onOrderUpdate,
}) => {
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [addedDishId, setAddedDishId] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const handleQuickAddDish = async (dishId: string) => {
    try {
      const updated = await api.addToCart(token, dishId, 1, false);
      onCartUpdate(updated);
      const prev = await api.previewOrder(token);
      onPreviewUpdate(prev);
      setAddedDishId(dishId);
      window.setTimeout(() => {
        setAddedDishId((cur) => (cur === dishId ? null : cur));
      }, 1500);
    } catch (err) {
      if (
        err instanceof ApiClientError &&
        err.code === "CART_RESTAURANT_MISMATCH"
      ) {
        if (
          window.confirm(
            "Your cart has items from another restaurant. Switch to this restaurant?"
          )
        ) {
          const replaced = await api.addToCart(token, dishId, 1, true);
          onCartUpdate(replaced);
          const prev = await api.previewOrder(token);
          onPreviewUpdate(prev);
          setAddedDishId(dishId);
          window.setTimeout(() => {
            setAddedDishId((cur) => (cur === dishId ? null : cur));
          }, 1500);
        }
      }
    }
  };

  const renderInline = (line: string, keyPrefix: string): React.ReactNode[] => {
    const parts = line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    return parts.map((part, idx) => {
      if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
        return <strong key={`${keyPrefix}-${idx}`}>{part.slice(2, -2)}</strong>;
      }
      if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
        return (
          <code key={`${keyPrefix}-${idx}`} className="inline-code">
            {part.slice(1, -1)}
          </code>
        );
      }
      return <React.Fragment key={`${keyPrefix}-${idx}`}>{part}</React.Fragment>;
    });
  };

  const renderFormattedMessage = (text: string) => {
    const lines = text.split("\n");
    const blocks: React.ReactNode[] = [];
    let listItems: string[] = [];

    const flushList = (keyBase: number) => {
      if (listItems.length === 0) return;
      blocks.push(
        <ul key={`ul-${keyBase}`} className="msg-list">
          {listItems.map((item, idx) => (
            <li key={`li-${keyBase}-${idx}`}>
              {renderInline(item, `li-${keyBase}-${idx}`)}
            </li>
          ))}
        </ul>
      );
      listItems = [];
    };

    lines.forEach((rawLine, idx) => {
      const trimmed = rawLine.trim();
      if (trimmed.startsWith("- ")) {
        listItems.push(trimmed.slice(2));
      } else {
        flushList(idx);
        if (trimmed === "") {
          blocks.push(<div key={`sp-${idx}`} className="msg-spacer" />);
        } else {
          blocks.push(
            <p key={`p-${idx}`} className="msg-para">
              {renderInline(rawLine, `p-${idx}`)}
            </p>
          );
        }
      }
    });
    flushList(lines.length);
    return blocks;
  };

  const sendMessage = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed || streaming) return;
    setInput("");
    setStreaming(true);

    const userMsg: ChatMessage = {
      id: `u-${Date.now()}`,
      role: "user",
      text: trimmed,
    };
    const assistantId = `a-${Date.now()}`;
    const initialAssistant: ChatMessage = {
      id: assistantId,
      role: "assistant",
      text: "",
      tools: [],
    };

    onMessagesChange((prev) => [...prev, userMsg, initialAssistant]);

    try {
      await api.streamChat(
        token,
        { session_id: sessionId, message: trimmed },
        (ev, data) => {
          if (ev === "session" && typeof data.session_id === "string") {
            onSessionId(data.session_id);
          } else if (ev === "tool_start") {
            const toolItem: ToolTraceItem = {
              tool_name: String(data.tool_name ?? ""),
              purpose: String(data.purpose ?? ""),
              status: "running",
            };
            onMessagesChange((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, tools: [...(m.tools ?? []), toolItem] }
                  : m
              )
            );
          } else if (ev === "tool_result") {
            onMessagesChange((prev) =>
              prev.map((m) => {
                if (m.id !== assistantId) return m;
                const tools = [...(m.tools ?? [])];
                const idx = tools.findIndex(
                  (t) =>
                    t.tool_name === data.tool_name && t.status === "running"
                );
                const updated: ToolTraceItem = {
                  tool_name: String(data.tool_name ?? ""),
                  purpose: String(data.purpose ?? ""),
                  status: data.status === "ok" ? "ok" : "error",
                  duration_ms: Number(data.duration_ms ?? 0),
                  error_code:
                    typeof data.error_code === "string"
                      ? data.error_code
                      : null,
                };
                if (idx >= 0) tools[idx] = updated;
                else tools.push(updated);
                return { ...m, tools };
              })
            );
          } else if (ev === "cart_update" && data.cart) {
            onCartUpdate(data.cart as CartOut);
          } else if (ev === "confirmation_request" && data.preview) {
            const prevObj = data.preview as OrderPreview;
            onPreviewUpdate(prevObj);
            onMessagesChange((prev) =>
              prev.map((m) => {
                if (m.id === assistantId) {
                  return { ...m, preview: prevObj, previewState: "active" };
                }
                if (m.preview && m.previewState === "active") {
                  return { ...m, previewState: "superseded" };
                }
                return m;
              })
            );
          } else if (ev === "restaurants_list" && Array.isArray(data.restaurants)) {
            const restList = data.restaurants as RestaurantSummary[];
            onMessagesChange((prev) =>
              prev.map((m) =>
                m.id === assistantId ? { ...m, restaurants: restList } : m
              )
            );
          } else if (ev === "menu_list" && data.menu) {
            const menuObj = data.menu as MenuResponse;
            onMessagesChange((prev) =>
              prev.map((m) =>
                m.id === assistantId ? { ...m, menu: menuObj } : m
              )
            );
          } else if (ev === "order_update" && data.order) {
            const ord = data.order as OrderOut;
            onOrderUpdate(ord);
            if (ord.status === "PLACED") {
              onMessagesChange((prev) =>
                prev.map((m) =>
                  m.preview && m.previewState === "active"
                    ? { ...m, previewState: "confirmed" }
                    : m
                )
              );
            }
          } else if (ev === "message_delta" && typeof data.delta === "string") {
            onMessagesChange((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, text: m.text + String(data.delta) }
                  : m
              )
            );
          } else if (ev === "error") {
            onMessagesChange((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? {
                      ...m,
                      error: `${data.code ?? "ERROR"}: ${data.message ?? "Something went wrong"}`,
                    }
                  : m
              )
            );
          } else if (ev === "done") {
            if (typeof data.message === "string") {
              onMessagesChange((prev) =>
                prev.map((m) =>
                  m.id === assistantId && !m.text
                    ? { ...m, text: String(data.message) }
                    : m
                )
              );
            }
            if (data.order) {
              onPreviewUpdate(null);
              onMessagesChange((prev) =>
                prev.map((m) =>
                  m.preview && m.previewState === "active"
                    ? { ...m, previewState: "confirmed" }
                    : m
                )
              );
            }
          }
        }
      );
    } catch (err) {
      onMessagesChange((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? {
                ...m,
                error:
                  err instanceof Error ? err.message : "Failed to stream chat.",
              }
            : m
        )
      );
    } finally {
      setStreaming(false);
      setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: "smooth" }), 50);
    }
  };

  return (
    <div className="chat-panel">
      <div className="panel-header">
        <div className="genie-header-brand">
          <div
            className={`genie-orb ${streaming ? "thinking" : ""}`}
            aria-hidden="true"
          >
            <svg viewBox="0 0 32 32" className="genie-svg">
              <path
                d="M7 21h18a1 1 0 0 1 1 1v2H6v-2a1 1 0 0 1 1-1zm9-12a8 8 0 0 1 8 8v2H8v-2a8 8 0 0 1 8-8zm0-3a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3z"
                fill="currentColor"
              />
              <path
                d="M23.5 5.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7.7-1.8z"
                fill="#fde68a"
              />
            </svg>
          </div>
          <div>
            <h2>Genie Concierge</h2>
            <span className="muted small">
              {streaming
                ? "Finding the best dishes for you…"
                : "Your personal food concierge • Tailored to your taste & diet"}
            </span>
          </div>
        </div>
        <div className="header-right">
          {messages.length > 0 && (
            <button
              type="button"
              className="btn-link"
              disabled={streaming}
              onClick={onClearChat}
            >
              Clear chat
            </button>
          )}
        </div>
      </div>

      <div className="chat-messages">
        {messages.length === 0 && (
          <div className="craving-hero">
            <div className="craving-kicker">Chef-Curated Discovery</div>
            <h3>What are you craving right now?</h3>
            <p className="muted small">
              Tap a food mood below or type any craving — Genie filters by your
              diet, allergens, budget, and delivery ETA automatically.
            </p>
            <div className="food-mood-grid">
              {FOOD_SUGGESTIONS.filter(
                (item) =>
                  !CITY_CUISINES[city] ||
                  CITY_CUISINES[city].includes(item.cuisine)
              ).map((item) => (
                <button
                  key={item.title}
                  type="button"
                  className={`food-mood-card tone-${item.tone}`}
                  onClick={() => sendMessage(item.prompt)}
                >
                  <span className="mood-icon" aria-hidden="true">
                    {item.icon}
                  </span>
                  <div className="mood-copy">
                    <strong>{item.title}</strong>
                    <span>{item.subtitle}</span>
                  </div>
                  <span className="mood-arrow" aria-hidden="true">
                    →
                  </span>
                </button>
              ))}
            </div>
            <div className="quick-chip-row">
              {QUICK_ACTIONS.map((p) => (
                <button
                  key={p}
                  type="button"
                  className="chip"
                  onClick={() => sendMessage(p)}
                >
                  {p}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map((msg) => (
          <div key={msg.id} className={`msg-row ${msg.role}`}>
            <div className={`msg-bubble ${msg.role}`}>
              <div className="msg-text">
                {msg.text ? (
                  msg.role === "assistant" ? (
                    renderFormattedMessage(msg.text)
                  ) : (
                    msg.text
                  )
                ) : msg.role === "assistant" && streaming ? (
                  <span className="typing-wave" aria-label="Genie is thinking">
                    <span />
                    <span />
                    <span />
                  </span>
                ) : (
                  ""
                )}
              </div>

              {msg.error && <div className="alert error">{msg.error}</div>}

              {msg.restaurants && msg.restaurants.length > 0 && (
                <div className="chat-rest-grid">
                  {msg.restaurants.map((r) => (
                    <div key={r.id} className="chat-rest-card">
                      <div>
                        <strong>{r.name}</strong>
                        <div className="muted small">
                          {r.cuisine} • ★ {r.rating} • ~{r.eta_minutes}m •{" "}
                          {r.eligible_dish_count} dishes
                        </div>
                      </div>
                      <button
                        type="button"
                        className="btn-secondary small"
                        disabled={streaming}
                        onClick={() => sendMessage(`menu from ${r.name}`)}
                      >
                        View Menu →
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {msg.menu && msg.menu.dishes.length > 0 && (
                <div className="chat-menu-list">
                  {msg.menu.dishes.map((d) => {
                    const isAdded = addedDishId === d.id;
                    return (
                      <div key={d.id} className="chat-dish-row">
                        <div>
                          <div className="dish-title">
                            <strong>{d.name}</strong>
                            <span className={`pill ${d.veg_type}`}>
                              {d.veg_type}
                            </span>
                          </div>
                          <div className="muted small">
                            {formatRupees(d.price_paise)} • Spice{" "}
                            {d.spice_level}/5
                          </div>
                        </div>
                        <button
                          type="button"
                          className={
                            isAdded ? "btn-confirm small" : "btn-primary small"
                          }
                          onClick={() => handleQuickAddDish(d.id)}
                        >
                          {isAdded ? "✓ Added!" : "+ Add"}
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}

              {msg.preview && (
                <div className="inline-preview-actions">
                  <span className="small muted">
                    Preview total: {formatRupees(msg.preview.total_paise)} • ETA ~
                    {msg.preview.eta_minutes}m
                  </span>
                  {msg.previewState === "confirmed" ? (
                    <button
                      type="button"
                      className="btn-secondary small"
                      disabled
                    >
                      ✓ Order Confirmed
                    </button>
                  ) : msg.previewState === "superseded" ? (
                    <button
                      type="button"
                      className="btn-secondary small"
                      disabled
                    >
                      Preview Updated
                    </button>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="btn-secondary small"
                        disabled={streaming}
                        onClick={() => sendMessage("another restaurants")}
                      >
                        Change Restaurant
                      </button>
                      <button
                        type="button"
                        className="btn-confirm small"
                        disabled={streaming}
                        onClick={() => {
                          onMessagesChange((prev) =>
                            prev.map((m) =>
                              m.id === msg.id
                                ? { ...m, previewState: "confirmed" }
                                : m
                            )
                          );
                          sendMessage(
                            msg.preview?.requires_high_value_confirmation
                              ? "confirm high value"
                              : "yes"
                          );
                        }}
                      >
                        {msg.preview.requires_high_value_confirmation
                          ? "Confirm High-Value (>₹2,000)"
                          : "Confirm Order"}
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        ))}
        <div ref={bottomRef} />
      </div>

      <form
        className="chat-input-bar"
        onSubmit={(e) => {
          e.preventDefault();
          sendMessage(input);
        }}
      >
        <input
          type="text"
          value={input}
          disabled={streaming}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask Genie (e.g. 'spicy veg under 300 in 30 mins')..."
        />
        <button
          type="submit"
          className="btn-primary"
          disabled={streaming || !input.trim()}
        >
          {streaming ? "Sending..." : "Send"}
        </button>
      </form>
    </div>
  );
};
