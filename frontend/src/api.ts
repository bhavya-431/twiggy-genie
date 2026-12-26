import type {
  CartOut,
  Diet,
  MenuResponse,
  OrderOut,
  OrderPreview,
  RestaurantSummary,
  UserProfile,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

export class ApiClientError extends Error {
  code: string;
  status: number;
  details?: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details?: Record<string, unknown>
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const err = data?.error;
    throw new ApiClientError(
      res.status,
      err?.code ?? "REQUEST_FAILED",
      err?.message ?? `Request failed (${res.status})`,
      err?.details
    );
  }
  return data as T;
}

export function formatRupees(paise: number): string {
  if (paise % 100 === 0) return `₹${paise / 100}`;
  return `₹${(paise / 100).toFixed(2)}`;
}

export const api = {
  signup(payload: {
    email: string;
    password: string;
    display_name: string;
    address: string;
    city: string;
    diet: Diet;
    allergens: string[];
    budget: number;
  }): Promise<{ token: string; user: UserProfile }> {
    return request("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  login(payload: {
    email: string;
    password: string;
  }): Promise<{ token: string; user: UserProfile }> {
    return request("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  evalToken(payload: {
    diet: Diet;
    allergens: string[];
    city: string;
    budget: number;
  }): Promise<{ token: string }> {
    return request("/api/eval/token", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  logout(token: string): Promise<{ ok: boolean }> {
    return request("/api/auth/logout", { method: "POST" }, token);
  },

  getProfile(token: string): Promise<UserProfile> {
    return request("/api/profile", {}, token);
  },

  updateProfile(
    token: string,
    payload: Partial<{
      display_name: string;
      address: string | null;
      city: string;
      diet: Diet;
      allergens: string[];
      default_budget: number;
    }>
  ): Promise<UserProfile> {
    return request(
      "/api/profile",
      { method: "PATCH", body: JSON.stringify(payload) },
      token
    );
  },

  searchRestaurants(
    token: string,
    params: {
      city?: string;
      cuisine?: string;
      budget?: number;
      min_rating?: number;
      max_eta?: number;
      open_only?: boolean;
    }
  ): Promise<{
    results: RestaurantSummary[];
    unmet_constraints: Array<{ constraint: string; reason: string }>;
  }> {
    const qs = new URLSearchParams();
    if (params.city) qs.set("city", params.city);
    if (params.cuisine) qs.set("cuisine", params.cuisine);
    if (params.budget) qs.set("budget", String(params.budget));
    if (params.min_rating) qs.set("min_rating", String(params.min_rating));
    if (params.max_eta) qs.set("max_eta", String(params.max_eta));
    if (params.open_only) qs.set("open_only", "true");
    return request(`/api/restaurants?${qs.toString()}`, {}, token);
  },

  getMenu(token: string, restaurantId: string): Promise<MenuResponse> {
    return request(`/api/restaurants/${restaurantId}/menu`, {}, token);
  },

  getCart(token: string): Promise<CartOut> {
    return request("/api/cart", {}, token);
  },

  addToCart(
    token: string,
    dishId: string,
    quantity: number,
    replaceCart = false
  ): Promise<CartOut> {
    return request(
      "/api/cart/items",
      {
        method: "POST",
        body: JSON.stringify({
          dish_id: dishId,
          quantity,
          replace_cart: replaceCart,
        }),
      },
      token
    );
  },

  updateCartItem(
    token: string,
    itemId: string,
    quantity: number
  ): Promise<CartOut> {
    return request(
      `/api/cart/items/${itemId}`,
      { method: "PATCH", body: JSON.stringify({ quantity }) },
      token
    );
  },

  removeCartItem(token: string, itemId: string): Promise<CartOut> {
    return request(`/api/cart/items/${itemId}`, { method: "DELETE" }, token);
  },

  clearCart(token: string): Promise<{ ok: boolean }> {
    return request("/api/cart", { method: "DELETE" }, token);
  },

  previewOrder(token: string, notes?: string): Promise<OrderPreview> {
    return request(
      "/api/orders/preview",
      { method: "POST", body: JSON.stringify({ notes: notes || null }) },
      token
    );
  },

  placeOrder(
    token: string,
    confirmationId: string,
    highValueConfirmed = false
  ): Promise<OrderOut> {
    return request(
      "/api/orders",
      {
        method: "POST",
        body: JSON.stringify({
          confirmation_id: confirmationId,
          high_value_confirmed: highValueConfirmed,
        }),
      },
      token
    );
  },

  listOrders(token: string): Promise<{ orders: OrderOut[] }> {
    return request("/api/orders", {}, token);
  },

  trackOrder(token: string, orderId: string): Promise<OrderOut> {
    return request(`/api/orders/${orderId}`, {}, token);
  },

  cancelOrder(
    token: string,
    orderId: string,
    reason?: string
  ): Promise<OrderOut> {
    return request(
      `/api/orders/${orderId}/cancel`,
      { method: "POST", body: JSON.stringify({ reason: reason || null }) },
      token
    );
  },

  async streamChat(
    token: string,
    payload: { session_id?: string | null; message: string },
    onEvent: (event: string, data: Record<string, unknown>) => void
  ): Promise<void> {
    const res = await fetch(`${API_BASE}/api/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(payload),
    });
    if (!res.ok || !res.body) {
      const text = await res.text();
      throw new Error(text || `Chat stream failed (${res.status})`);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() ?? "";
      for (const block of parts) {
        if (!block.trim()) continue;
        let evName = "message";
        let dataStr = "{}";
        for (const line of block.split("\n")) {
          if (line.startsWith("event: ")) evName = line.slice(7).trim();
          else if (line.startsWith("data: ")) dataStr = line.slice(6).trim();
        }
        try {
          onEvent(evName, JSON.parse(dataStr));
        } catch {
          // Ignore malformed partial frame
        }
      }
    }
  },
};
