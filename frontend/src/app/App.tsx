import { QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { RouterProvider } from "react-router-dom";
import { queryClient } from "@/app/queryClient";
import { router } from "@/app/router";
import { PageErrorBoundary } from "@/components/ui/PageErrorBoundary";
import { AuthProvider } from "@/features/auth/context/AuthContext";
import { BagProvider } from "@/features/bag/context/BagContext";

export function App() {
  return (
    <PageErrorBoundary>
      <MotionConfig reducedMotion="user">
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            <BagProvider>
              <RouterProvider router={router} />
            </BagProvider>
          </AuthProvider>
        </QueryClientProvider>
      </MotionConfig>
    </PageErrorBoundary>
  );
}
