import "server-only";

/**
 * The Langfuse project entry is fixed deployment configuration. A browser can never
 * supply a redirect target, and an invalid value simply disables the open action.
 */
export function langfuseProjectUrl(
  source: string | undefined = process.env.COMPASS_LANGFUSE_PROJECT_URL,
): string | null {
  const raw = (source ?? "").trim();
  if (!raw) return null;
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    return null;
  }
  const local = ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local)) return null;
  if (url.username || url.password || url.search || url.hash) return null;
  if (url.pathname === "/" || url.pathname === "") return null;
  return url.toString();
}
