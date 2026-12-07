import { useEffect, useState } from "react";

import { Button } from "./Button";

type CopyState = "idle" | "copied" | "failed";

export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [state, setState] = useState<CopyState>("idle");

  useEffect(() => {
    if (state === "idle") return;
    const timer = setTimeout(() => setState("idle"), 4000);
    return () => clearTimeout(timer);
  }, [state]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      setState("failed");
    }
  };

  return (
    <span className="row">
      <Button small onClick={copy}>
        {state === "copied" ? "Copied" : label}
      </Button>
      <span role="status" className={state === "failed" ? "small text-danger" : "visually-hidden"}>
        {state === "copied" ? "Copied to the clipboard." : null}
        {state === "failed" ? "Copying was blocked. Select the text and copy it instead." : null}
      </span>
    </span>
  );
}
