import { API_CREDENTIALS, API_ORIGIN } from "./api-credentials.ts";
import { clearLocalData } from "./privacy-storage.ts";

export async function endAccountSession(
  clearBrowserData: () => boolean = () => clearLocalData("all"),
): Promise<void> {
  const response = await fetch(API_ORIGIN + "/auth/logout", {
    method: "POST",
    credentials: API_CREDENTIALS,
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(10000),
  });
  if (response.status !== 204) throw new Error("Logout not confirmed");
  clearBrowserData();
}
