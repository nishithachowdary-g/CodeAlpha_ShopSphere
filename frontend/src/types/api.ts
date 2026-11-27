export type UserRole = "CUSTOMER" | "ADMIN";

export interface User {
  id: string;
  email: string;
  first_name: string;
  last_name: string;
  full_name: string;
  phone: string;
  role: UserRole;
  created_at: string;
}

export interface Address {
  id: string;
  label: string;
  full_name: string;
  phone: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface CategorySummary {
  id: string;
  name: string;
  slug: string;
}

export interface Category extends CategorySummary {
  description: string;
  parent_slug: string | null;
  sort_order: number;
  children: CategorySummary[];
}

export interface ProductImage {
  id: string;
  image: string;
  alt_text: string;
  is_primary: boolean;
  sort_order: number;
}

export interface ProductVariant {
  id: string;
  sku: string;
  label: string;
  attributes: Record<string, string>;
  price: string;
  stock_qty: number;
  in_stock: boolean;
  is_default: boolean;
}

export interface ProductListItem {
  id: string;
  name: string;
  slug: string;
  subtitle: string;
  brand: string;
  category: CategorySummary;
  base_price: string;
  compare_at_price: string | null;
  primary_image: ProductImage | null;
  total_stock: number;
  in_stock: boolean;
  average_rating: number | null;
  review_count: number;
  is_featured: boolean;
}

export interface ProductDetail extends ProductListItem {
  description: string;
  variants: ProductVariant[];
  images: ProductImage[];
  created_at: string;
}

export interface ProductReview {
  id: string;
  author_name: string;
  rating: number;
  title: string;
  comment: string;
  is_verified_purchase: boolean;
  created_at: string;
}

export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface ProductFilterParams {
  category?: string;
  search?: string;
  min_price?: string;
  max_price?: string;
  in_stock?: boolean;
  brand?: string;
  is_featured?: boolean;
  ordering?: string;
  page?: number;
  page_size?: number;
}

export interface ApiErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    details?: Record<string, unknown>;
  };
}
