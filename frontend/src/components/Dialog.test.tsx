import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmDialog } from "./Dialog";

describe("confirmation dialog", () => {
  it("keeps a destructive action disabled until the slug is typed exactly", async () => {
    const onConfirm = vi.fn();
    render(
      <ConfirmDialog
        open
        title="Delete Acme?"
        confirmLabel="Delete organization"
        tone="danger"
        confirmText="acme"
        onConfirm={onConfirm}
        onClose={() => undefined}
      />,
    );
    const user = userEvent.setup();
    const dialog = screen.getByRole("dialog", { name: "Delete Acme?" });
    const confirm = screen.getByRole("button", { name: "Delete organization" });
    expect(dialog).toHaveAttribute("open");
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(/to confirm/), "acm");
    expect(confirm).toBeDisabled();
    await user.type(screen.getByLabelText(/to confirm/), "e");
    expect(confirm).toBeEnabled();

    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it("closes from the cancel button", async () => {
    const onClose = vi.fn();
    render(
      <ConfirmDialog
        open
        title="Revoke key?"
        confirmLabel="Revoke key"
        onConfirm={() => undefined}
        onClose={onClose}
      />,
    );
    await userEvent.setup().click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalled();
  });
});
