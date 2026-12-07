# Almanac web app

React 19 + TypeScript single-page application for Almanac, built with Vite. The backend serves the built files
from `frontend/dist` (set `ALMANAC_FRONTEND_DIST`); in development Vite proxies `/api` to `http://localhost:8000`.

## Scripts

| Command             | What it does                                                                       |
| ------------------- | ---------------------------------------------------------------------------------- |
| `npm ci`            | Install the pinned dependencies from `package-lock.json`                           |
| `npm run dev`       | Development server on http://localhost:5173 (start the API on port 8000 first)     |
| `npm run build`     | Type-check, then build to `dist/`                                                  |
| `npm run typecheck` | `tsc --noEmit` with strict settings                                                |
| `npm run lint`      | ESLint (typescript-eslint strict, react-hooks, jsx-a11y strict) and Prettier check |
| `npm run format`    | Rewrite files with Prettier                                                        |
| `npm test`          | Vitest and Testing Library in jsdom                                                |
| `npm run e2e`       | Playwright journeys in `e2e/` against a throwaway stack (see below)                |

## End-to-end tests

`e2e/` holds Playwright journeys (sign-up to first forecast, inviting a viewer, two-factor sign-in, axe
accessibility checks, phone and tablet layouts). `playwright.config.ts` builds the app and starts
`scripts/e2e_server.py`, which runs a throwaway PostgreSQL (pgserver), the API and a worker on
http://127.0.0.1:8771 and deletes everything on exit. Mail goes to `e2e/.run/outbox.json`, where the tests
read verification and invitation links. One-time setup: `npx playwright install chromium`.

- `E2E_SKIP_BUILD=1` reuses `dist/`; `E2E_PYTHON="python"` runs the server with that interpreter instead of
  `uv run` (for example inside an activated backend virtualenv).
- `E2E_SCREENSHOTS=1 npx playwright test responsive` refreshes the README images in `docs/screenshots/`.

## Structure

```
src/
  api/         client.ts (fetch, CSRF, error normalization, uploads), types.ts (API contract),
               endpoints.ts (one function per endpoint), queries.ts (react-query keys and options)
  app/         router, route guards, layouts (sidebar / top bar), error pages, query client
  charts/      model.ts (d3 scales and paths, pure and tested), FanChart, CalibrationChart,
               AccuracyChart, ChartFrame (legend, keyboard cursor, tooltip, "show as table")
  components/  buttons, form fields, native <dialog> confirmation, feedback states, toasts, QR code
  lib/         formatting, validation, recommendation explanation, small hooks
  pages/       auth, onboarding, overview, replenishment, SKU detail, data, runs, monitoring,
               settings, account
  styles/      tokens.css (docs/design/DESIGN_SYSTEM.md), base, layout and component CSS
  test/        test setup and helpers
```

Signed-out pages are in the main bundle; each signed-in page is a separate chunk loaded on first visit.

## Conventions

- Types in `src/api/types.ts` follow `docs/architecture/API.md`; where the backend returns more (or differently
  shaped) data, a comment on the type says so.
- No inline `<style>` or `<script>`: the API's Content-Security-Policy allows only same-origin styles and scripts.
- Colours, spacing and type sizes come from the tokens in `styles/tokens.css`; dark mode follows
  `prefers-color-scheme` with the same token names.
- Every chart has an accessible summary, keyboard navigation of its points and an equivalent table.
