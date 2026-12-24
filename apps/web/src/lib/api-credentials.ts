// The controlled loopback API uses non-credentialed CORS. Session-based deployments opt in at build time.
const authMode = process.env.NEXT_PUBLIC_CR_AUTH_MODE;
const sessionAuth = authMode === "oidc" || authMode === "local";
const configured = process.env.NEXT_PUBLIC_API_ORIGIN?.trim();
const allowInsecureLoopback = process.env.NEXT_PUBLIC_CR_ALLOW_INSECURE_LOOPBACK === "1";

function isLoopback(hostname: string): boolean {
  return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "[::1]" || hostname === "::1";
}

function apiOrigin(): string {
  if (!configured && !sessionAuth) return "http://127.0.0.1:8000";
  if (!configured) throw new Error("NEXT_PUBLIC_API_ORIGIN is required for session authentication");
  const url = new URL(configured);
  const insecureLoopback = url.protocol === "http:" && isLoopback(url.hostname) && (!sessionAuth || allowInsecureLoopback);
  if (
    (url.protocol !== "https:" && !insecureLoopback) ||
    url.username || url.password || url.href !== url.origin + "/"
  ) {
    throw new Error("NEXT_PUBLIC_API_ORIGIN must be a valid origin (HTTPS for session authentication)");
  }
  return url.origin;
}

export const API_ORIGIN = apiOrigin();
export const API_CREDENTIALS: RequestCredentials = sessionAuth ? "include" : "omit";
