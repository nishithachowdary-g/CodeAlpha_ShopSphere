import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { BagContext, type BagContextValue, type BagItem } from "@/features/bag/context/useBag";

const STORAGE_KEY = "shopsphere_local_bag_v1";

function loadInitialBag(): BagItem[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? (parsed as BagItem[]) : [];
  } catch {
    return [];
  }
}

export function BagProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<BagItem[]>(loadInitialBag);
  const [isOpen, setIsOpen] = useState(false);

  useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    } catch {
      // Ignore storage quota errors in restricted browsing modes
    }
  }, [items]);

  const openBag = useCallback(() => setIsOpen(true), []);
  const closeBag = useCallback(() => setIsOpen(false), []);

  const addItem = useCallback(
    (incoming: Omit<BagItem, "quantity">, quantity = 1) => {
      if (incoming.maxStock <= 0 || quantity <= 0) return;

      setItems((prev) => {
        const existing = prev.find((item) => item.variantId === incoming.variantId);
        if (existing) {
          const nextQty = Math.min(existing.quantity + quantity, incoming.maxStock);
          return prev.map((item) =>
            item.variantId === incoming.variantId
              ? { ...item, ...incoming, quantity: nextQty }
              : item,
          );
        }
        return [
          ...prev,
          { ...incoming, quantity: Math.min(quantity, incoming.maxStock) },
        ];
      });
      setIsOpen(true);
    },
    [],
  );

  const updateQuantity = useCallback((variantId: string, quantity: number) => {
    setItems((prev) => {
      if (quantity <= 0) {
        return prev.filter((item) => item.variantId !== variantId);
      }
      return prev.map((item) =>
        item.variantId === variantId
          ? { ...item, quantity: Math.min(quantity, item.maxStock) }
          : item,
      );
    });
  }, []);

  const removeItem = useCallback((variantId: string) => {
    setItems((prev) => prev.filter((item) => item.variantId !== variantId));
  }, []);

  const clearBag = useCallback(() => setItems([]), []);

  const totalCount = useMemo(
    () => items.reduce((acc, item) => acc + item.quantity, 0),
    [items],
  );
  const subtotal = useMemo(
    () => items.reduce((acc, item) => acc + item.unitPrice * item.quantity, 0),
    [items],
  );

  const value = useMemo<BagContextValue>(
    () => ({
      items,
      isOpen,
      totalCount,
      subtotal,
      openBag,
      closeBag,
      addItem,
      updateQuantity,
      removeItem,
      clearBag,
    }),
    [items, isOpen, totalCount, subtotal, openBag, closeBag, addItem, updateQuantity, removeItem, clearBag],
  );

  return <BagContext.Provider value={value}>{children}</BagContext.Provider>;
}
