export type Diet = "veg" | "nonveg" | "jain" | "eggetarian";

export const CITIES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Chennai",
  "Pune",
] as const;

export const DIETS: Diet[] = ["veg", "jain", "eggetarian", "nonveg"];

export const ALLERGENS = [
  "dairy",
  "gluten",
  "soy",
  "peanut",
  "tree_nut",
  "egg",
  "shellfish",
] as const;

export const CUISINES = [
  "South Indian",
  "Chinese",
  "Street Food",
  "Healthy",
  "North Indian",
  "Seafood",
  "Biryani",
  "Desserts",
] as const;

export interface UserProfile {
  id: string;
  email: string | null;
  display_name: string;
  address: string | null;
  city: string;
  diet: Diet;
  allergens: string[];
  default_budget_paise: number | null;
  default_budget: number | null;
  is_eval_user: boolean;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  description_is_untrusted: boolean;
  rating: number;
  price_band: number;
  open_hours: string;
  is_open: boolean;
  eta_minutes: number;
  eta_is_estimate: boolean;
  veg_suitable: boolean;
  jain_suitable: boolean;
  eligible_dish_count: number;
}

export interface DishOut {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price_paise: number;
  price: number;
  prep_minutes: number;
  eta_minutes: number;
  rating: number;
  is_available: boolean;
  diet_compatible: boolean;
  allergen_safe: boolean;
  available_for_user: boolean;
}

export interface MenuResponse {
  restaurant: {
    id: string;
    name: string;
    city: string;
    cuisine: string;
    description: string;
    description_is_untrusted: boolean;
    rating: number;
    price_band: number;
    open_hours: string;
    is_open: boolean;
    eta_minutes: number;
    eta_is_estimate: boolean;
  };
  dishes: DishOut[];
}

export interface CartItem {
  id: string;
  dish_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  allergens: string[];
  spice_level: number;
  quantity: number;
  unit_price_paise: number;
  unit_price: number;
  line_total_paise: number;
  line_total: number;
  prep_minutes: number;
  is_available: boolean;
}

export interface CartOut {
  id: string;
  restaurant: {
    id: string;
    name: string;
    city: string;
    cuisine: string;
    is_open: boolean;
    open_hours: string;
  } | null;
  items: CartItem[];
  subtotal_paise: number;
  subtotal: number;
  fees_paise: number;
  fees: number;
  total_paise: number;
  total: number;
  eta_minutes: number | null;
  eta_is_estimate: boolean;
  version: number;
  is_open: boolean | null;
  profile_budget_paise: number | null;
  profile_budget_exceeded: boolean;
}

export interface OrderPreview {
  confirmation_id: string;
  expires_at: string;
  restaurant: {
    id: string;
    name: string;
    city: string;
    cuisine: string;
    is_open: boolean;
    open_hours: string;
  };
  items: Array<{
    dish_id: string;
    name: string;
    quantity: number;
    unit_price_paise: number;
    unit_price: number;
    line_total_paise: number;
    line_total: number;
  }>;
  subtotal_paise: number;
  fees_paise: number;
  total_paise: number;
  eta_minutes: number;
  eta_is_estimate: boolean;
  notes: string | null;
  requires_high_value_confirmation: boolean;
  high_value_threshold_paise: number;
}

export interface OrderOut {
  id: string;
  restaurant_id: string;
  status: string;
  items: Array<{
    dish_id: string;
    name: string;
    quantity: number;
    line_total_paise: number;
  }>;
  subtotal_paise: number;
  fees_paise: number;
  total_paise: number;
  delivery_address: string | null;
  notes: string | null;
  eta_minutes: number;
  eta_is_estimate: boolean;
  high_value_confirmed: boolean;
  placed_at: string;
  cancelled_at: string | null;
  delivered_at: string | null;
  cancel_reason: string | null;
  history: Array<{
    status: string;
    changed_at: string;
    source: string;
  }>;
}

export interface ToolTraceItem {
  tool_name: string;
  purpose: string;
  status: "running" | "ok" | "error";
  duration_ms?: number;
  error_code?: string | null;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  tools?: ToolTraceItem[];
  preview?: OrderPreview | null;
  previewState?: "active" | "confirmed" | "superseded";
  restaurants?: RestaurantSummary[] | null;
  menu?: MenuResponse | null;
  error?: string | null;
}
