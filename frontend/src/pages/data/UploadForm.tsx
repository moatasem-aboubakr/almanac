import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import { useNavigate } from "react-router";

import { data } from "../../api/endpoints";
import { keys } from "../../api/queries";
import type { UploadKind } from "../../api/types";
import { Button } from "../../components/Button";
import { FormError } from "../../components/Feedback";
import { useNotify } from "../../components/Toasts";
import { formatBytes, formatPercent } from "../../lib/format";

export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;

export function fileProblem(file: File): string | null {
  if (!/\.csv$/i.test(file.name) && file.type !== "text/csv") return "Choose a CSV file (ending in .csv).";
  if (file.size === 0) return "This file is empty.";
  if (file.size > MAX_UPLOAD_BYTES) return `This file is ${formatBytes(file.size)}. The limit is 50 MB.`;
  return null;
}

const KINDS: { value: UploadKind; label: string; help: string }[] = [
  { value: "sales", label: "Sales history", help: "Order lines or daily or weekly totals per SKU." },
  { value: "catalog", label: "Product catalogue", help: "Costs, lead times, stock on hand and on order." },
];

export function UploadForm({ slug }: { slug: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const notify = useNotify();
  const inputId = useId();
  const errorId = useId();
  const input = useRef<HTMLInputElement>(null);
  const abort = useRef<AbortController | null>(null);
  const [kind, setKind] = useState<UploadKind>("sales");
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [progress, setProgress] = useState(0);

  const upload = useMutation({
    mutationFn: (chosen: File) => {
      abort.current = new AbortController();
      setProgress(0);
      return data.upload(slug, kind, chosen, { onProgress: setProgress, signal: abort.current.signal });
    },
    onSuccess: async ({ status, body }) => {
      await queryClient.invalidateQueries({ queryKey: keys.uploads(slug) });
      notify(
        status === 200
          ? "This file was uploaded before. Showing its report."
          : "File received. Checking it now.",
      );
      void navigate(`/o/${encodeURIComponent(slug)}/data/uploads/${body.id}`);
    },
  });

  const choose = (chosen: File | undefined) => {
    if (!chosen) return;
    upload.reset();
    setFile(chosen);
    setProblem(fileProblem(chosen));
  };

  const onDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    choose(event.dataTransfer.files[0]);
  };

  const cancelled = upload.error instanceof DOMException && upload.error.name === "AbortError";

  return (
    <div className="stack">
      <fieldset className="fieldset">
        <legend>What is in the file?</legend>
        {KINDS.map((option) => (
          <label key={option.value} className="checkbox">
            <input
              type="radio"
              name="upload-kind"
              value={option.value}
              checked={kind === option.value}
              disabled={upload.isPending}
              onChange={() => setKind(option.value)}
            />
            <span>
              {option.label} <span className="muted small">{option.help}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {/* Dropping a file is a shortcut for pointer users; the file input inside is the keyboard path. */}
      {/* eslint-disable-next-line jsx-a11y/no-static-element-interactions */}
      <div
        className="dropzone"
        data-dragging={dragging}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <p>Drag a CSV file here, or choose one. UTF-8, up to 50 MB.</p>
        <input
          ref={input}
          id={inputId}
          className="file-input"
          type="file"
          accept=".csv,text/csv"
          aria-describedby={problem ? errorId : undefined}
          aria-invalid={problem ? true : undefined}
          disabled={upload.isPending}
          onChange={(event: ChangeEvent<HTMLInputElement>) => choose(event.target.files?.[0])}
        />
        <label className="btn btn--secondary" htmlFor={inputId}>
          Choose a file
        </label>
        {file ? (
          <p>
            <strong>{file.name}</strong> <span className="muted">({formatBytes(file.size)})</span>
          </p>
        ) : null}
        {problem ? (
          <p id={errorId} className="field__error" role="alert">
            {problem}
          </p>
        ) : null}
        {upload.isPending ? (
          <div className="progress" aria-live="polite">
            <div
              className="progress__bar"
              role="progressbar"
              aria-label="Upload progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(progress * 100)}
            >
              <div className="progress__fill" style={{ width: `${progress * 100}%` }} />
            </div>
            <span className="progress__label">
              {progress < 1 ? `Uploading · ${formatPercent(progress)}` : "Saving the file…"}
            </span>
          </div>
        ) : null}
        <div className="form-actions">
          <Button
            variant="primary"
            disabled={!file || problem !== null}
            pending={upload.isPending}
            onClick={() => file && upload.mutate(file)}
          >
            {upload.isPending ? "Uploading…" : `Upload ${kind === "sales" ? "sales history" : "catalogue"}`}
          </Button>
          {upload.isPending ? <Button onClick={() => abort.current?.abort()}>Cancel upload</Button> : null}
        </div>
        {cancelled ? <p role="status">Upload cancelled.</p> : <FormError error={upload.error} />}
      </div>
    </div>
  );
}
