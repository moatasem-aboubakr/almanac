import { ApiError } from "../api/client";

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "Something went wrong. Try again.";
}

export function requestId(error: unknown): string | null {
  return error instanceof ApiError ? error.requestId : null;
}

export function isApiError(error: unknown, code: ApiError["code"]): boolean {
  return error instanceof ApiError && error.code === code;
}
