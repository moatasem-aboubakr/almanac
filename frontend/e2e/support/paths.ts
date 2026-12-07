import { mkdirSync } from "node:fs";
import path from "node:path";

/** frontend/ */
export const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..", "..");
export const REPO_ROOT = path.resolve(FRONTEND_ROOT, "..");

/** Files shared between the server and the tests of one run (git-ignored). */
export const RUN_DIR = path.join(FRONTEND_ROOT, "e2e", ".run");
mkdirSync(RUN_DIR, { recursive: true });

/** Where scripts/e2e_server.py writes every email it sends (JSON list of {to, subject, text}). */
export const OUTBOX = path.join(RUN_DIR, "outbox.json");
/** The organization built by the onboarding journey, reused by the journeys that depend on it. */
export const OWNER_STATE = path.join(RUN_DIR, "owner.json");
export const OWNER_STORAGE = path.join(RUN_DIR, "owner-storage.json");

export const SCREENSHOT_DIR = path.join(REPO_ROOT, "docs", "screenshots");
