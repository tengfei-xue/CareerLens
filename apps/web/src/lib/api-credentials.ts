// The controlled loopback API uses non-credentialed CORS. Session-based deployments opt in at build time.
export const API_CREDENTIALS: RequestCredentials =
  process.env.NEXT_PUBLIC_CR_AUTH_MODE === "oidc" ? "include" : "omit";
