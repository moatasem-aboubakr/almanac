import type { ButtonHTMLAttributes } from "react";

import { cx } from "../lib/cx";

export type ButtonVariant = "primary" | "secondary" | "quiet" | "danger" | "danger-solid";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  small?: boolean;
  block?: boolean;
  /** Disables the button and marks it busy while its action runs. */
  pending?: boolean;
}

export function Button({
  variant = "secondary",
  small = false,
  block = false,
  pending = false,
  type = "button",
  className,
  disabled,
  children,
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={cx("btn", `btn--${variant}`, small && "btn--small", block && "btn--block", className)}
      disabled={disabled === true || pending}
      aria-busy={pending || undefined}
      {...rest}
    >
      {children}
    </button>
  );
}
