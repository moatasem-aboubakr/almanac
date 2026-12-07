import { useEffect, useId, useRef, useState, type SubmitEvent, type ReactNode } from "react";

import { Button } from "./Button";
import { FormError } from "./Feedback";

interface ConfirmDialogProps {
  open: boolean;
  title: string;
  children?: ReactNode;
  confirmLabel: string;
  pendingLabel?: string;
  tone?: "primary" | "danger";
  /** When set, the confirm button stays disabled until this exact text is typed. */
  confirmText?: string;
  confirmTextLabel?: ReactNode;
  pending?: boolean;
  error?: unknown;
  onConfirm: () => void;
  onClose: () => void;
}

/**
 * A modal confirmation on the native <dialog> element: the browser traps focus, makes the page behind it
 * inert, closes it with Escape and returns focus to the element that opened it.
 */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  pendingLabel,
  tone = "primary",
  confirmText,
  confirmTextLabel,
  pending = false,
  error,
  onConfirm,
  onClose,
}: ConfirmDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const inputId = useId();
  const [typed, setTyped] = useState("");

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) {
      setTyped("");
      dialog.showModal();
    } else if (!open && dialog.open) {
      dialog.close();
    }
  }, [open]);

  const blocked = confirmText !== undefined && typed !== confirmText;

  const submit = (event: SubmitEvent) => {
    event.preventDefault();
    if (!blocked && !pending) onConfirm();
  };

  return (
    <dialog
      ref={ref}
      className="dialog"
      aria-labelledby={titleId}
      onClose={onClose}
      onCancel={(event) => {
        if (pending) event.preventDefault();
      }}
    >
      <form className="dialog__body" onSubmit={submit}>
        <h2 id={titleId}>{title}</h2>
        {children}
        {confirmText !== undefined ? (
          <div className="field">
            <label className="field__label" htmlFor={inputId}>
              {confirmTextLabel ?? (
                <>
                  Type <code>{confirmText}</code> to confirm
                </>
              )}
            </label>
            <input
              id={inputId}
              className="input"
              value={typed}
              autoComplete="off"
              spellCheck={false}
              onChange={(event) => setTyped(event.target.value)}
            />
          </div>
        ) : null}
        <FormError error={error} />
        <div className="dialog__actions">
          <Button onClick={() => ref.current?.close()} disabled={pending}>
            Cancel
          </Button>
          <Button
            type="submit"
            variant={tone === "danger" ? "danger-solid" : "primary"}
            disabled={blocked}
            pending={pending}
          >
            {pending && pendingLabel ? pendingLabel : confirmLabel}
          </Button>
        </div>
      </form>
    </dialog>
  );
}
