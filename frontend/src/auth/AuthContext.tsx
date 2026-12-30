/* eslint-disable react-refresh/only-export-components */
import { createContext, useContext, useEffect, useState } from "react";
import {
  onSessionRenewed,
  resetSessionExpiry,
} from "../shared/session";
import { postLogout } from "./apiClient";
import { refreshSession, sessionIsOver, sessionNeedsRefresh } from "./refresh";
import {
  claimTab,
  clearSession,
  readSession,
  storeSession,
  type SessionAnswer,
  type SessionUser,
} from "./sessionStore";

interface AuthContextType {
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (answer: SessionAnswer) => void;
  logout: () => void;
  getCurrentUser: () => SessionUser | null;
  initialize: () => void;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export const AuthProvider = ({ children }: { children: React.ReactNode }) => {
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [user, setUser] = useState<SessionUser | null>(null);

  useEffect(() => {
    initialize();
    // Once, when the page loads. `initialize` is a new function every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A refresh from module scope (the axios interceptor, the websocket, the
  // renewal timer) has already written the cookies. This is how the React tree
  // hears about it, so the next renewal is timed from the new expiry.
  useEffect(() => onSessionRenewed((next) => adopt(next)), []);

  const adopt = (next: SessionUser | null) => {
    claimTab(next?.id ?? null);
    setIsAuthenticated(Boolean(next));
    setUser(next);
  };

  const login = (answer: SessionAnswer) => {
    // A new session can expire again; the latch in `session.ts` is closed for
    // the life of the tab otherwise, and the second sign-in of the day would
    // never be told it had ended.
    resetSessionExpiry();
    adopt(storeSession(answer));
  };

  const logout = () => {
    // Revoke the session server-side, not just this browser's copy of it.
    // Best effort and deliberately not awaited: the local sign-out must happen
    // whether or not the request does, and there is nothing a user could do
    // about a failure. When the session is already over — this is also the
    // path an expiry takes — the server answers 204 and nothing changes.
    void postLogout();
    clearSession();
    adopt(null);
  };

  const getCurrentUser = () => {
    return user;
  };

  /**
   * Decide, once, whether this browser is signed in.
   *
   * The interesting case is the one that used to be a sign-out: a token that
   * has expired, or is about to. Before refresh rotation the only answer was
   * to clear everything and show the login form, which is what "left the tab
   * open overnight" felt like. Now the refresh cookie outlives the access
   * token by weeks, so the honest first move is to try to use it, and only
   * treat the session as over when that fails.
   *
   * `isLoading` stays true across the attempt, which is what `RequireAuth`
   * waits on — without that, one render with `isAuthenticated: false` bounces
   * the user to the login screen before the refresh has answered.
   */
  const initialize = async () => {
    const stored = readSession();

    if (sessionNeedsRefresh(stored)) {
      const renewed = await refreshSession();
      if (renewed) {
        resetSessionExpiry();
        adopt(renewed);
      } else {
        // Only when the server refused. A 429 or an outage during a reload says
        // nothing about the session, and clearing here would erase the hint
        // cookie, stranding a refresh cookie that still works: nothing would
        // ever try it again. Left alone, the next load picks it back up.
        if (sessionIsOver()) clearSession();
        adopt(null);
      }
      setIsLoading(false);
      return;
    }

    adopt(stored);
    setIsLoading(false);
  };

  const values = {
    isAuthenticated,
    isLoading,
    login,
    logout,
    getCurrentUser,
    initialize,
  };

  return <AuthContext.Provider value={values}>{children}</AuthContext.Provider>;
};

export const useAuth = () => {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
};
