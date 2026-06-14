/**
 * Thin client over the `atta` CLI's §7.3 JSON contract. All intelligence lives
 * behind the CLI/daemon socket; the extension only shells out and renders.
 */
import { homedir } from "os";
import { join } from "path";

export interface AttaImage {
  id: number;
  path: string;
  caption: string | null;
  tags: string[];
  width: number | null;
  height: number | null;
  score: number;
  collection: { id: number; title: string | null } | null;
}

export interface AttaCollection {
  id: number;
  title: string | null;
  summary: string | null;
  path: string;
  score: number;
}

export interface SearchPayload {
  images: AttaImage[];
  collections: AttaCollection[];
}

/** Expand a leading `~` to the home dir; fall back to the documented default. */
export function resolveAttaPath(raw: string | undefined): string {
  const path = (raw ?? "").trim() || "~/.local/bin/atta";
  return path.startsWith("~") ? join(homedir(), path.slice(1)) : path;
}

export function basename(path: string): string {
  const parts = path.split("/");
  return parts[parts.length - 1] || path;
}

/** Map a failed CLI invocation to an actionable, humane message. */
export function attaErrorMessage(error: Error, bin: string): string {
  const message = error.message || String(error);
  if (message.includes("ENOENT")) {
    return `atta CLI not found at ${bin} — set its path in extension preferences.`;
  }
  if (message.toLowerCase().includes("json") || message.includes("Unexpected")) {
    return "Could not parse atta output — is the index initialized? Run `atta init`.";
  }
  return message;
}
