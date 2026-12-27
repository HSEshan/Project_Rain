import type { components } from "../generated/api";
import { Cookies } from "react-cookie";

/**
 * What the page knows about its session: who is signed in, and until when.
 *
 * No token is here, and none can be. Both are `httpOnly` cookies that the server
 * sets and the browser sends by itself (`backend/rest_api/src/auth/cookies.py`).
 * This is a readable copy of what the server said when it set them. It proves
 * nothing, and the server never looks at it.
 *
 * A cookie rather than React state, because the axios interceptor and the
 * websocket need it outside React, and every tab has to see the same answer.
 */

const cookies = new Cookies();

const USER_COOKIE = "rain_user";

/** Written by versions before 2026-12, the first with the token in it. */
const OLD_COOKIES = ["token", "user"];

/**
 * Set by the server beside the refresh cookie, and readable, which the refresh
 * cookie deliberately is not. It answers one question — is there a session in
 * this browser worth asking about — so that a visitor who has never signed in
 * does not send a refresh request from the public landing page and collect a
 * 401 for it. It is not a credential and is never treated as one.
 */
const SESSION_HINT_COOKIE = "rain_session";

export type SessionUser = {
  id: string;
  username: string;
  /** When the access token expires, in seconds since the epoch. */
  exp: number;
};

/** What the server answers to a sign-in or a renewal. */
export type SessionAnswer = components["schemas"]["Token"];

/** Remember this session until its access token expires, and return its user. */
export function storeSession(answer: SessionAnswer): SessionUser {
  const user = {
    id: answer.user_id,
    username: answer.username,
    exp: answer.expires_at,
  };
  cookies.set(USER_COOKIE, user, {
    path: "/",
    sameSite: "lax",
    expires: new Date(user.exp * 1000),
  });
  forgetOldCookies();
  return user;
}

export function hasSessionHint(): boolean {
  return Boolean(cookies.get(SESSION_HINT_COOKIE));
}

export function readSession(): SessionUser | null {
  return cookies.get(USER_COOKIE) ?? null;
}

export function clearSession(): void {
  cookies.remove(USER_COOKIE, { path: "/" });
  forgetOldCookies();
  // The server clears this too, on logout and on a refused refresh. Clearing
  // it here as well covers the local sign-out that happens before, or without,
  // that request landing.
  cookies.remove(SESSION_HINT_COOKIE, { path: "/" });
}

function forgetOldCookies(): void {
  for (const name of OLD_COOKIES) cookies.remove(name, { path: "/" });
}

/** Whose data this tab is showing. */
let tabUserId: string | null = null;

export function claimTab(userId: string | null): void {
  tabUserId = userId;
}

/**
 * Another tab signed in as someone else, and every tab shares its cookies, so
 * from here on this one would act as them while showing the old account.
 */
export function tabIsStale(session: SessionUser | null): boolean {
  return Boolean(session && tabUserId && session.id !== tabUserId);
}

/** Start again as whoever is signed in now. Never settles: the page is going. */
export function restartTab(): Promise<never> {
  window.location.reload();
  return new Promise(() => {});
}
