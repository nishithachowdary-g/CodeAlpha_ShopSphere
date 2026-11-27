import { lazy, Suspense, type ReactNode } from "react";
import { createBrowserRouter } from "react-router-dom";
import { MainLayout } from "@/components/layout/MainLayout";
import { RouteFallback } from "@/components/ui/RouteFallback";

const LandingPage = lazy(() =>
  import("@/features/catalog/pages/LandingPage").then((m) => ({ default: m.LandingPage })),
);
const CatalogPage = lazy(() =>
  import("@/features/catalog/pages/CatalogPage").then((m) => ({ default: m.CatalogPage })),
);
const ProductDetailPage = lazy(() =>
  import("@/features/catalog/pages/ProductDetailPage").then((m) => ({
    default: m.ProductDetailPage,
  })),
);
const WishlistPage = lazy(() =>
  import("@/features/wishlist/pages/WishlistPage").then((m) => ({ default: m.WishlistPage })),
);
const CheckoutPage = lazy(() =>
  import("@/features/checkout/pages/CheckoutPage").then((m) => ({ default: m.CheckoutPage })),
);
const OrdersPage = lazy(() =>
  import("@/features/orders/pages/OrdersPage").then((m) => ({ default: m.OrdersPage })),
);
const OrderDetailPage = lazy(() =>
  import("@/features/orders/pages/OrderDetailPage").then((m) => ({
    default: m.OrderDetailPage,
  })),
);
const LoginPage = lazy(() =>
  import("@/features/auth/pages/LoginPage").then((m) => ({ default: m.LoginPage })),
);
const RegisterPage = lazy(() =>
  import("@/features/auth/pages/RegisterPage").then((m) => ({ default: m.RegisterPage })),
);
const AccountPage = lazy(() =>
  import("@/features/auth/pages/AccountPage").then((m) => ({ default: m.AccountPage })),
);
const NotFoundPage = lazy(() =>
  import("@/app/NotFoundPage").then((m) => ({ default: m.NotFoundPage })),
);

function withSuspense(node: ReactNode) {
  return <Suspense fallback={<RouteFallback />}>{node}</Suspense>;
}

export const router = createBrowserRouter([
  {
    path: "/",
    element: <MainLayout />,
    children: [
      { index: true, element: withSuspense(<LandingPage />) },
      { path: "products", element: withSuspense(<CatalogPage />) },
      { path: "products/:slug", element: withSuspense(<ProductDetailPage />) },
      { path: "wishlist", element: withSuspense(<WishlistPage />) },
      { path: "checkout", element: withSuspense(<CheckoutPage />) },
      { path: "orders", element: withSuspense(<OrdersPage />) },
      { path: "orders/:orderNumber", element: withSuspense(<OrderDetailPage />) },
      { path: "login", element: withSuspense(<LoginPage />) },
      { path: "register", element: withSuspense(<RegisterPage />) },
      { path: "account", element: withSuspense(<AccountPage />) },
      { path: "*", element: withSuspense(<NotFoundPage />) },
    ],
  },
]);
