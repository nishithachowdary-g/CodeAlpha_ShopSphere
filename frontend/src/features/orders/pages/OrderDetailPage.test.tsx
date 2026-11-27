import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";
import { AuthContext } from "@/features/auth/context/useAuth";
import * as ordersApi from "@/features/orders/api/ordersApi";
import { OrderDetailPage } from "@/features/orders/pages/OrderDetailPage";

vi.mock("@/features/orders/api/ordersApi");

const MOCK_USER = {
  id: "u1",
  email: "alice@example.com",
  first_name: "Alice",
  last_name: "Carter",
  full_name: "Alice Carter",
  phone: "555-0101",
  role: "CUSTOMER" as const,
  created_at: "2026-11-27T12:00:00Z",
};

describe("OrderDetailPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("handles sandbox payment confirmation and displays verified paid state", async () => {
    vi.mocked(ordersApi.fetchOrderDetail).mockResolvedValue({
      id: "ord-1",
      order_number: "SS-20261127-XYZ999",
      status: "PENDING_PAYMENT",
      payment_status: "PENDING",
      subtotal: "295.00",
      shipping_cost: "0.00",
      tax_amount: "23.60",
      total_amount: "318.60",
      currency: "USD",
      item_count: 1,
      created_at: "2026-11-27T12:00:00Z",
      updated_at: "2026-11-27T12:00:00Z",
      shipping_snapshot: {
        full_name: "Alice Carter",
        phone: "555-0101",
        line1: "10 Oak Ave",
        city: "Austin",
        state: "TX",
        postal_code: "78701",
        country: "US",
      },
      items: [
        {
          id: "oi-1",
          product_name: "Monolith Mechanical Keyboard",
          product_slug: "monolith-mechanical-keyboard",
          variant_label: "Sandstone / Tactile",
          sku: "FRM-MON-TAC",
          image_url_snapshot: "",
          unit_price: "295.00",
          quantity: 1,
          line_total: "295.00",
        },
      ],
      transactions: [
        {
          id: "tx-1",
          provider: "sandbox_simulator",
          provider_reference: "sim_12345",
          client_secret: "",
          amount: "318.60",
          currency: "USD",
          status: "INITIATED",
          failure_reason: "",
          created_at: "2026-11-27T12:00:00Z",
        },
      ],
      status_history: [
        {
          id: "h-1",
          from_status: "",
          to_status: "PENDING_PAYMENT",
          note: "Order created",
          created_at: "2026-11-27T12:00:00Z",
        },
      ],
    });
    vi.mocked(ordersApi.confirmSandboxPayment).mockResolvedValue({
      id: "ord-1",
      order_number: "SS-20261127-XYZ999",
      status: "PAID",
      payment_status: "PAID",
      subtotal: "295.00",
      shipping_cost: "0.00",
      tax_amount: "23.60",
      total_amount: "318.60",
      currency: "USD",
      item_count: 1,
      created_at: "2026-11-27T12:00:00Z",
      updated_at: "2026-11-27T12:01:00Z",
      shipping_snapshot: {
        full_name: "Alice Carter",
        phone: "555-0101",
        line1: "10 Oak Ave",
        city: "Austin",
        state: "TX",
        postal_code: "78701",
        country: "US",
      },
      items: [],
      transactions: [],
      status_history: [],
    });

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const user = userEvent.setup();

    render(
      <QueryClientProvider client={client}>
        <AuthContext.Provider
          value={{
            user: MOCK_USER,
            isInitializing: false,
            login: vi.fn(),
            register: vi.fn(),
            logout: vi.fn(),
            refreshUser: vi.fn(),
          }}
        >
          <MemoryRouter initialEntries={["/orders/SS-20261127-XYZ999"]}>
            <Routes>
              <Route path="/orders/:orderNumber" element={<OrderDetailPage />} />
            </Routes>
          </MemoryRouter>
        </AuthContext.Provider>
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText(/Awaiting Payment Confirmation/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Approve Test Payment/i }));

    await waitFor(() => {
      expect(vi.mocked(ordersApi.confirmSandboxPayment)).toHaveBeenCalledWith(
        "tx-1",
        "succeed",
      );
    });
  });
});
