// The controlled loopback API uses non-credentialed CORS. Session-based deployments opt in at build time.
const oidc = process.env.NEXT_PUBLIC_CR_AUTH_MODE === "oidc";
const configured = process.env.NEXT_PUBLIC_API_ORIGIN?.trim();

function apiOrigin(): string {
  if (!configured && !oidc) return "http://127.0.0.1:8000";
  if (!configured) throw new Error("NEXT_PUBLIC_API_ORIGIN is required in OIDC mode");
  const url = new URL(configured);
  if (
    (url.protocol !== "https:" && (oidc || url.protocol !== "http:")) ||
    url.username || url.password || url.href !== url.origin + "/"
  ) {
    throw new Error("NEXT_PUBLIC_API_ORIGIN must be an HTTP origin (HTTPS for OIDC)");
  }
  return url.origin;
}

export const API_ORIGIN = apiOrigin();
export const API_CREDENTIALS: RequestCredentials = oidc ? "include" : "omit";
