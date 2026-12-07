import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { Outlet, ScrollRestoration, useNavigate } from "react-router";

import { onSessionInterrupted, setCsrfToken } from "../api/client";
import { ToastProvider } from "../components/Toasts";
import { signInPath } from "./guards";

const PUBLIC_PREFIXES = [
  "/sign-in",
  "/sign-up",
  "/forgot-password",
  "/reset-password",
  "/verify-email",
  "/check-email",
  "/invitations",
];

/**
 * App-wide concerns: toasts, scroll restoration and what happens when a request finds the session gone
 * (expired, revoked, signed out in another tab) or waiting for its second factor.
 */
export function Root() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  useEffect(() => {
    onSessionInterrupted((code) => {
      const { pathname, search } = window.location;
      if (PUBLIC_PREFIXES.some((prefix) => pathname.startsWith(prefix))) return;
      if (code === "mfa_required") {
        void navigate("/sign-in/mfa");
        return;
      }
      setCsrfToken(null);
      queryClient.clear();
      void navigate(signInPath(`${pathname}${search}`), { replace: true });
    });
    return () => onSessionInterrupted(null);
  }, [navigate, queryClient]);

  return (
    <ToastProvider>
      <ScrollRestoration />
      <Outlet />
    </ToastProvider>
  );
}
