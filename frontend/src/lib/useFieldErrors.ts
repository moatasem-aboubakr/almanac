import { useCallback, useRef, useState } from "react";
import { flushSync } from "react-dom";

import { ApiError } from "../api/client";
import { focusFirstInvalid } from "../components/Field";

export type FieldErrors = Record<string, string>;

/**
 * Field-level errors for one form. `check` shows the given problems and moves focus to the first invalid
 * field; it returns true when there are none. `fromServer` does the same with an API error's field errors
 * and returns whether the error was about fields at all.
 */
export function useFieldErrors() {
  const formRef = useRef<HTMLFormElement>(null);
  const [errors, setErrors] = useState<FieldErrors>({});

  const check = useCallback((found: Record<string, string | null | undefined>) => {
    const clean: FieldErrors = {};
    for (const [field, message] of Object.entries(found)) if (message) clean[field] = message;
    flushSync(() => setErrors(clean));
    focusFirstInvalid(formRef.current);
    return Object.keys(clean).length === 0;
  }, []);

  const fromServer = useCallback(
    (error: unknown) => {
      if (!(error instanceof ApiError)) return false;
      const fields = error.fieldErrors;
      if (Object.keys(fields).length === 0) return false;
      check(fields);
      return true;
    },
    [check],
  );

  return { formRef, errors, check, fromServer };
}
