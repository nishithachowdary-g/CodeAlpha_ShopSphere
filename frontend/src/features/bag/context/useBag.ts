import { createContext, useContext } from "react";

export interface BagItem {
  variantId: string;
  productSlug: string;
  productName: string;
  brand: string;
  variantLabel: string;
  sku: string;
  unitPrice: number;
  maxStock: number;
  imageUrl: string | null;
  quantity: number;
}

export interface BagContextValue {
  items: BagItem[];
  isOpen: boolean;
  totalCount: number;
  subtotal: number;
  openBag: () => void;
  closeBag: () => void;
  addItem: (item: Omit<BagItem, "quantity">, quantity?: number) => void;
  updateQuantity: (variantId: string, quantity: number) => void;
  removeItem: (variantId: string) => void;
  clearBag: () => void;
}

export const BagContext = createContext<BagContextValue | null>(null);

export function useBag(): BagContextValue {
  const ctx = useContext(BagContext);
  if (!ctx) {
    throw new Error("useBag must be used inside BagProvider.");
  }
  return ctx;
}
