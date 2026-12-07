# ADR 007: React SPA served from the API origin

## Decision
A React + TypeScript single-page application is built by Vite and served by the API process from the same
origin. No CORS is enabled.

## Alternatives
- Server-rendered templates: simpler, but the forecast explorer and tables need rich client-side
  interaction.
- A separate frontend origin: needs CORS with credentials and widens the CSRF surface.

## Consequences
Cookies stay first-party with `SameSite=Lax`, the CSP can be `'self'` only, and one container serves
everything.
