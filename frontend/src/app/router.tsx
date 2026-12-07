import type { QueryClient } from "@tanstack/react-query";
import type { RouteObject } from "react-router";

import { CheckEmail } from "../pages/auth/CheckEmail";
import { ForgotPassword } from "../pages/auth/ForgotPassword";
import { MfaChallenge } from "../pages/auth/MfaChallenge";
import { ResetPassword } from "../pages/auth/ResetPassword";
import { SignIn } from "../pages/auth/SignIn";
import { SignUp } from "../pages/auth/SignUp";
import { VerifyEmail } from "../pages/auth/VerifyEmail";
import { AppLayout } from "./AppLayout";
import { AuthLayout, WideAuthLayout } from "./AuthLayout";
import { guestOnly, homeRedirect, orgLoader, requireUser } from "./guards";
import { NotFound, PageError, RootError } from "./RouteError";
import { Root } from "./Root";

/*
 * Signed-out pages ship in the main bundle so sign-in renders at once; every signed-in page is its own chunk,
 * loaded on first visit, which keeps charts and the QR encoder out of the initial download.
 */
export function createRoutes(queryClient: QueryClient): RouteObject[] {
  return [
    {
      element: <Root />,
      errorElement: <RootError />,
      children: [
        {
          element: <AuthLayout />,
          children: [
            {
              loader: guestOnly(queryClient),
              children: [
                { path: "sign-in", element: <SignIn /> },
                { path: "sign-up", element: <SignUp /> },
                { path: "forgot-password", element: <ForgotPassword /> },
              ],
            },
            { path: "check-email", element: <CheckEmail /> },
            { path: "verify-email", element: <VerifyEmail /> },
            { path: "reset-password", element: <ResetPassword /> },
            { path: "sign-in/mfa", element: <MfaChallenge /> },
            {
              path: "invitations/accept",
              lazy: async () => ({
                Component: (await import("../pages/auth/AcceptInvitation")).AcceptInvitation,
              }),
            },
          ],
        },
        {
          loader: requireUser(queryClient),
          children: [
            { index: true, loader: homeRedirect(queryClient) },
            {
              element: <WideAuthLayout />,
              children: [
                {
                  path: "onboarding",
                  lazy: async () => ({ Component: (await import("../pages/auth/CreateOrg")).CreateOrg }),
                },
              ],
            },
            {
              element: <AppLayout />,
              errorElement: <RootError />,
              children: [
                {
                  path: "account",
                  errorElement: <PageError />,
                  lazy: async () => ({
                    Component: (await import("../pages/account/AccountPage")).AccountPage,
                  }),
                },
                {
                  path: "o/:slug",
                  loader: orgLoader(queryClient),
                  errorElement: <PageError />,
                  children: [
                    {
                      errorElement: <PageError />,
                      children: [
                        {
                          index: true,
                          lazy: async () => ({ Component: (await import("../pages/org/Overview")).Overview }),
                        },
                        {
                          path: "start",
                          lazy: async () => ({
                            Component: (await import("../pages/org/GetStarted")).GetStarted,
                          }),
                        },
                        {
                          path: "replenishment",
                          lazy: async () => ({
                            Component: (await import("../pages/org/Replenishment")).Replenishment,
                          }),
                        },
                        {
                          path: "skus/:code",
                          lazy: async () => ({
                            Component: (await import("../pages/org/SkuDetail")).SkuDetail,
                          }),
                        },
                        {
                          path: "data",
                          lazy: async () => ({
                            Component: (await import("../pages/data/DataPage")).DataPage,
                          }),
                        },
                        {
                          path: "data/uploads/:uploadId",
                          lazy: async () => ({
                            Component: (await import("../pages/data/UploadDetail")).UploadDetail,
                          }),
                        },
                        {
                          path: "runs",
                          lazy: async () => ({
                            Component: (await import("../pages/runs/RunsPage")).RunsPage,
                          }),
                        },
                        {
                          path: "runs/:runId",
                          lazy: async () => ({
                            Component: (await import("../pages/runs/RunDetail")).RunDetail,
                          }),
                        },
                        {
                          path: "monitoring",
                          lazy: async () => ({
                            Component: (await import("../pages/org/Monitoring")).Monitoring,
                          }),
                        },
                        {
                          path: "settings",
                          lazy: async () => ({
                            Component: (await import("../pages/settings/SettingsLayout")).SettingsLayout,
                          }),
                          children: [
                            {
                              index: true,
                              lazy: async () => ({
                                Component: (await import("../pages/settings/General")).GeneralSettings,
                              }),
                            },
                            {
                              path: "members",
                              lazy: async () => ({
                                Component: (await import("../pages/settings/Members")).MembersSettings,
                              }),
                            },
                            {
                              path: "api-keys",
                              lazy: async () => ({
                                Component: (await import("../pages/settings/ApiKeys")).ApiKeysSettings,
                              }),
                            },
                            {
                              path: "billing",
                              lazy: async () => ({
                                Component: (await import("../pages/settings/Billing")).BillingSettings,
                              }),
                            },
                            {
                              path: "audit",
                              lazy: async () => ({
                                Component: (await import("../pages/settings/Audit")).AuditSettings,
                              }),
                            },
                            {
                              path: "data",
                              lazy: async () => ({
                                Component: (await import("../pages/settings/DataRights")).DataRightsSettings,
                              }),
                            },
                          ],
                        },
                      ],
                    },
                  ],
                },
              ],
            },
          ],
        },
        { path: "*", element: <NotFound /> },
      ],
    },
  ];
}
