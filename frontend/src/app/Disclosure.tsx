import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useLocation } from "react-router";

interface DisclosureMenuProps {
  buttonClassName: string;
  buttonContent: ReactNode;
  buttonLabel?: string;
  menuClassName?: string;
  children: ReactNode;
}

/** A button that shows a list of links and actions; closes on Escape, outside clicks and navigation. */
export function DisclosureMenu({
  buttonClassName,
  buttonContent,
  buttonLabel,
  menuClassName,
  children,
}: DisclosureMenuProps) {
  const location = useLocation();
  const [openAt, setOpenAt] = useState<string | null>(null);
  const open = openAt === location.pathname;
  const setOpen = (value: boolean) => setOpenAt(value ? location.pathname : null);
  const id = useId();
  const container = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const onPointer = (event: PointerEvent) => {
      if (!container.current?.contains(event.target as Node)) setOpenAt(null);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpenAt(null);
        button.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div className="org-switcher" ref={container}>
      <button
        ref={button}
        type="button"
        className={buttonClassName}
        aria-expanded={open}
        aria-controls={id}
        aria-label={buttonLabel}
        onClick={() => setOpen(!open)}
      >
        {buttonContent}
      </button>
      <div id={id} hidden={!open} className={menuClassName ?? "menu"}>
        {children}
      </div>
    </div>
  );
}
