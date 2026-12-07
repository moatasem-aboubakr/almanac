/** Error codes the server sends (backend errors.py and app.py), written once: the type comes from the list. */
const SERVER_ERROR_CODES = [
  "unauthenticated",
  "mfa_required",
  "forbidden",
  "email_not_verified",
  "plan_limit",
  "not_found",
  "conflict",
  "invalid_input",
  "rate_limited",
  "unavailable",
  "internal_error",
] as const;

export type ErrorCode = (typeof SERVER_ERROR_CODES)[number] | "network_error";

const KNOWN_CODES: ReadonlySet<string> = new Set(SERVER_ERROR_CODES);

function isServerErrorCode(code: unknown): code is (typeof SERVER_ERROR_CODES)[number] {
  return typeof code === "string" && KNOWN_CODES.has(code);
}

export const API_BASE = "/api/v1";
const CSRF_COOKIE_SECURE = "__Host-almanac_csrf";
const CSRF_COOKIE_PLAIN = "almanac_csrf"; // local development over plain HTTP only

export class ApiError extends Error {
  readonly status: number;
  readonly code: ErrorCode;
  readonly details: Record<string, unknown>;
  readonly requestId: string | null;
  readonly retryAfter: number | null;

  constructor(init: {
    status: number;
    code: ErrorCode;
    message: string;
    details?: Record<string, unknown>;
    requestId?: string | null;
    retryAfter?: number | null;
  }) {
    super(init.message);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? {};
    this.requestId = init.requestId ?? null;
    this.retryAfter = init.retryAfter ?? null;
  }

  /** Field errors keyed by field name, from `details.fields` (validation) or `details.field` (service). */
  get fieldErrors(): Record<string, string> {
    const out: Record<string, string> = {};
    const fields = this.details.fields;
    if (Array.isArray(fields)) {
      for (const entry of fields as unknown[]) {
        if (isRecord(entry) && typeof entry.field === "string" && typeof entry.message === "string") {
          out[entry.field] ??= entry.message;
        }
      }
    }
    if (typeof this.details.field === "string") {
      out[this.details.field] ??= this.message;
    }
    return out;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const FALLBACK_MESSAGES: Record<number, { code: ErrorCode; message: string }> = {
  // The server's generic 400 code, bad_request, is not one the app handles specially.
  400: { code: "invalid_input", message: "The request was not valid. Reload and try again." },
  401: { code: "unauthenticated", message: "Sign in to continue." },
  403: { code: "forbidden", message: "You do not have permission to do this." },
  404: { code: "not_found", message: "Not found." },
  409: { code: "conflict", message: "This conflicts with the current state. Reload and try again." },
  422: { code: "invalid_input", message: "Some fields are invalid." },
  429: { code: "rate_limited", message: "Too many attempts. Try again later." },
  503: { code: "unavailable", message: "Almanac is temporarily unavailable. Try again in a minute." },
};

/** Turn any failed response into an ApiError, whether or not its body follows the error contract. */
export function normalizeError(status: number, body: unknown, headers: Headers): ApiError {
  const requestIdHeader = headers.get("x-request-id");
  const retryHeader = headers.get("retry-after");
  const retryAfter = retryHeader !== null && /^\d+$/.test(retryHeader) ? Number(retryHeader) : null;
  const fallback = FALLBACK_MESSAGES[status] ?? {
    code: "internal_error" as const,
    message: "Something went wrong on our side. Try again.",
  };
  const error = isRecord(body) && isRecord(body.error) ? body.error : null;
  if (error === null) {
    return new ApiError({ status, ...fallback, requestId: requestIdHeader, retryAfter });
  }
  const code = isServerErrorCode(error.code) ? error.code : fallback.code;
  return new ApiError({
    status,
    code,
    message: typeof error.message === "string" && error.message ? error.message : fallback.message,
    details: isRecord(error.details) ? error.details : {},
    requestId: typeof error.request_id === "string" ? error.request_id : requestIdHeader,
    retryAfter,
  });
}

export function networkError(): ApiError {
  return new ApiError({
    status: 0,
    code: "network_error",
    message: "Could not reach Almanac. Check your connection and try again.",
  });
}

// --- CSRF ------------------------------------------------------------------------------------------

let storedCsrfToken: string | null = null;

/** Remember the token returned by sign-in or the session endpoint; it is preferred over the cookie. */
export function setCsrfToken(token: string | null): void {
  storedCsrfToken = token;
}

/** A cookie's decoded value, or null when it is missing or malformed. Never throws. */
export function readCookie(name: string): string | null {
  for (const part of document.cookie.split(";")) {
    const index = part.indexOf("=");
    if (index === -1) continue;
    if (part.slice(0, index).trim() === name) {
      try {
        return decodeURIComponent(part.slice(index + 1).trim());
      } catch {
        return null;
      }
    }
  }
  return null;
}

/**
 * The token held in memory from sign-in or the session comes first. Cookies are only a fallback (after a
 * reload, before the session has loaded): a sibling subdomain can plant an unprefixed cookie ("cookie
 * tossing"), so over HTTPS only the __Host- cookie, which it cannot set, is read.
 */
export function csrfToken(): string | null {
  if (storedCsrfToken) return storedCsrfToken;
  const names =
    location.protocol === "https:" ? [CSRF_COOKIE_SECURE] : [CSRF_COOKIE_SECURE, CSRF_COOKIE_PLAIN];
  for (const name of names) {
    const value = readCookie(name);
    if (value) return value;
  }
  return null;
}

// --- session interruptions ---------------------------------------------------------------------------

type InterruptionHandler = (code: "unauthenticated" | "mfa_required") => void;
let interruptionHandler: InterruptionHandler | null = null;

/** Called when a request finds the session missing, expired or waiting for its second factor. */
export function onSessionInterrupted(handler: InterruptionHandler | null): void {
  interruptionHandler = handler;
}

// --- requests ----------------------------------------------------------------------------------------

export type Query = Record<string, string | number | boolean | null | undefined>;

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  query?: Query;
  signal?: AbortSignal;
  /** Set for requests whose 401 is an expected answer (sign-in, session probe) rather than a lost session. */
  handlesAuthErrors?: boolean;
}

export function buildUrl(path: string, query?: Query): string {
  const params = new URLSearchParams();
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
    }
  }
  const search = params.toString();
  return `${API_BASE}${path}${search ? `?${search}` : ""}`;
}

function headersFor(method: string, hasJsonBody: boolean): Headers {
  const headers = new Headers({ Accept: "application/json" });
  if (hasJsonBody) headers.set("Content-Type", "application/json");
  if (method !== "GET") {
    const token = csrfToken();
    if (token) headers.set("X-CSRF-Token", token);
  }
  return headers;
}

async function readBody(response: Response): Promise<unknown> {
  if (response.status === 204) return undefined;
  const type = response.headers.get("content-type") ?? "";
  if (!type.includes("json")) return undefined;
  try {
    return (await response.json()) as unknown;
  } catch {
    return undefined;
  }
}

function raise(error: ApiError, options: { handlesAuthErrors?: boolean }): never {
  if (!options.handlesAuthErrors && (error.code === "unauthenticated" || error.code === "mfa_required")) {
    interruptionHandler?.(error.code);
  }
  throw error;
}

async function send(path: string, options: RequestOptions): Promise<Response> {
  const method = options.method ?? "GET";
  const hasBody = options.body !== undefined;
  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method,
      credentials: "same-origin",
      headers: headersFor(method, hasBody),
      body: hasBody ? JSON.stringify(options.body) : null,
      signal: options.signal ?? null,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw networkError();
  }
  if (!response.ok) {
    raise(normalizeError(response.status, await readBody(response), response.headers), options);
  }
  return response;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await send(path, options);
  return (await readBody(response)) as T;
}

export interface DownloadedFile {
  blob: Blob;
  filename: string;
}

function filenameFrom(disposition: string | null, fallback: string): string {
  const match = disposition ? /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition) : null;
  const name = match?.[1] ? decodeURIComponent(match[1]) : fallback;
  return name.replace(/[/\\]/g, "_");
}

/** Fetch a file (CSV or ZIP export) with the session cookie, keeping the API's error handling. Use POST
 * (which sends the CSRF header) for exports that have side effects such as an audit entry or a quota. */
export async function download(
  path: string,
  fallbackName: string,
  query?: Query,
  method: "GET" | "POST" = "GET",
): Promise<DownloadedFile> {
  const response = await send(path, query ? { method, query } : { method });
  return {
    blob: await response.blob(),
    filename: filenameFrom(response.headers.get("content-disposition"), fallbackName),
  };
}

function parseXhrHeaders(raw: string): Headers {
  const headers = new Headers();
  for (const line of raw.trim().split(/[\r\n]+/)) {
    const index = line.indexOf(":");
    if (index > 0) headers.append(line.slice(0, index).trim(), line.slice(index + 1).trim());
  }
  return headers;
}

export interface UploadResult<T> {
  status: number;
  body: T;
}

/** Multipart upload with progress events, which fetch cannot report. */
export function uploadForm<T>(
  path: string,
  form: FormData,
  options: { onProgress?: (fraction: number) => void; signal?: AbortSignal } = {},
): Promise<UploadResult<T>> {
  return new Promise<UploadResult<T>>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", buildUrl(path));
    xhr.setRequestHeader("Accept", "application/json");
    const token = csrfToken();
    if (token) xhr.setRequestHeader("X-CSRF-Token", token);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) options.onProgress?.(event.loaded / event.total);
    };
    xhr.onerror = () => reject(networkError());
    xhr.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    xhr.onload = () => {
      let body: unknown;
      try {
        body = xhr.responseText ? (JSON.parse(xhr.responseText) as unknown) : undefined;
      } catch {
        body = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve({ status: xhr.status, body: body as T });
        return;
      }
      try {
        raise(normalizeError(xhr.status, body, parseXhrHeaders(xhr.getAllResponseHeaders())), {});
      } catch (error) {
        reject(error instanceof Error ? error : networkError());
      }
    };
    options.signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}
