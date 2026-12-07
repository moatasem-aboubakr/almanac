import { Outlet } from "react-router";

import { Brand } from "./Brand";

export function AuthLayout() {
  return (
    <div className="auth">
      <a className="skip-link" href="#main">
        Skip to main content
      </a>
      <Brand />
      <main id="main" tabIndex={-1} className="auth__card">
        <Outlet />
      </main>
    </div>
  );
}

export function WideAuthLayout() {
  return (
    <div className="auth">
      <a className="skip-link" href="#main">
        Skip to main content
      </a>
      <Brand />
      <main id="main" tabIndex={-1} className="auth__card auth__card--wide">
        <Outlet />
      </main>
    </div>
  );
}
