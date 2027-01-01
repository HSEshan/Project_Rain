import axios, { type InternalAxiosRequestConfig } from "axios";
import { emitSessionExpired } from "./session";
import { refreshSession, sessionIsOver } from "../auth/refresh";
import { readSession, restartTab, tabIsStale } from "../auth/sessionStore";

const apiUrl = "/api";

let account = new AbortController();

const apiClient = axios.create({
  signal: account.signal,
  baseURL: apiUrl,
  headers: {
    "Content-Type": "application/json",
  },
});

// Axios checks the signal again when an answer arrives, before callers can
// copy the previous account's data into the newly cleared stores.
export function cancelAccountRequests() {
  account.abort();
  account = new AbortController();
  apiClient.defaults.signal = account.signal;
}

// The browser sends the access cookie by itself, whoever it belongs to by now
apiClient.interceptors.request.use((config) =>
  tabIsStale(readSession()) ? restartTab() : config
);

/**
 * Routes where a 401 is an answer, not an expiry.
 *
 * Signing in with the wrong password is a 401 and must leave the form alone.
 * Without this, one typo on the login screen would "expire" a session that had
 * not started and bounce the user to the page they are already on. `/auth/logout`
 * is here for the opposite reason: a 401 from it means the session was already
 * gone, which is the outcome it was asking for.
 */
const AUTH_ROUTES = [
  "/auth/login",
  "/auth/register",
  "/auth/logout",
  "/demo/login",
];

/** Marks a request that has already been retried once after a refresh. */
type RetriableConfig = InternalAxiosRequestConfig & { _retriedAfterRefresh?: boolean };

apiClient.interceptors.response.use(
  (response) => response,
  async (error) => {
    const status = error?.response?.status;
    const config: RetriableConfig | undefined = error?.config;
    const url: string = config?.url ?? "";
    const isAuthRoute = AUTH_ROUTES.some((route) => url.startsWith(route));

    /**
     * A 401 is no longer proof that the session is over.
     *
     * With refresh rotation the ordinary cause is an access token that reached
     * the end of its hour while the app was idle, and the fix is a renewal the
     * user never sees. So: renew, replay the request that failed, and only
     * declare the session over when the renewal itself is refused. Retried at
     * most once — `refreshSession` succeeding and the retry 401ing again
     * means something other than expiry, and a loop between the two would hide
     * it behind an infinite refresh.
     *
     * `refreshSession` collapses concurrent callers, so the six requests a
     * freshly loaded page has in the air produce one refresh between them.
     */
    if (status === 401 && !isAuthRoute && config && !config._retriedAfterRefresh) {
      config._retriedAfterRefresh = true;
      // `force`, because the server has just contradicted the client's only
      // evidence. An unforced renewal judges the token by its `exp` and does
      // nothing when that still looks fine — so a token the
      // *server* rejects but the *browser* believes in renews nothing, the
      // retry fails identically, and the session ends with a valid refresh
      // cookie sitting unused. A browser clock a few minutes slow is enough to
      // cause it; so is a rotated `SECRET_KEY`.
      if (await refreshSession({ force: true })) return apiClient(config);
      if (sessionIsOver()) emitSessionExpired();
    } else if (status === 401 && !isAuthRoute) {
      emitSessionExpired();
    }

    // Rejected either way. The interceptor decides that the *session* is over;
    // what this particular caller shows about its own failed request is still
    // its business, and swallowing the error here would leave every `catch`
    // in the app waiting on a promise that never settles.
    return Promise.reject(error);
  }
);

export default apiClient;
