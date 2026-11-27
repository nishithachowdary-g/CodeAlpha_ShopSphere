import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { BagProvider } from "@/features/bag/context/BagContext";
import { useBag } from "@/features/bag/context/useBag";

const wrapper = ({ children }: { children: ReactNode }) => (
  <BagProvider>{children}</BagProvider>
);

describe("BagContext", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("adds items, clamps quantities to maxStock, and computes subtotal", () => {
    const { result } = renderHook(() => useBag(), { wrapper });

    act(() => {
      result.current.addItem(
        {
          variantId: "var-1",
          productSlug: "solis-anodized-desk-lamp",
          productName: "Solis Anodized Desk Lamp",
          brand: "Atelier Lumina",
          variantLabel: "Obsidian Matte",
          sku: "LUM-SOL-BLK",
          unitPrice: 249,
          maxStock: 2,
          imageUrl: null,
        },
        1,
      );
    });

    expect(result.current.totalCount).toBe(1);
    expect(result.current.subtotal).toBe(249);

    act(() => {
      result.current.updateQuantity("var-1", 5);
    });

    expect(result.current.totalCount).toBe(2);
    expect(result.current.subtotal).toBe(498);

    act(() => {
      result.current.removeItem("var-1");
    });

    expect(result.current.totalCount).toBe(0);
    expect(result.current.items).toHaveLength(0);
  });
});
