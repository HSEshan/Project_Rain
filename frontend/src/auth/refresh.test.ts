import axios from "axios";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import apiClient from "../shared/apiClientBase";
import { postLogin, postLogout } from "./apiClient";
import { refreshSession } from "./refresh";
import * as store from "./sessionStore";

const answer = (id: string, seconds = 3600) => ({
  access_token: "test",
  token_type: "bearer",
  user_id: id,
  username: id,
  expires_at: Math.floor(Date.now() / 1000) + seconds,
});
const reload = vi.fn();

beforeEach(() => {
  reload.mockReset();
  vi.stubGlobal("location", { ...window.location, reload });
  document.cookie = "rain_session=1; path=/";
});

afterEach(() => {
  store.clearSession();
  store.claimTab(null);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("keeps no token or email where a script can read it", () => {
  document.cookie = "token=old.jwt; path=/";
  document.cookie = "user=old; path=/";
  const body = { ...answer("me"), access_token: "secret.jwt", email: "me@example.test" };
  store.storeSession(body);
  expect(store.readSession()).toEqual({ id: "me", username: "me", exp: body.expires_at });
  expect(document.cookie).not.toMatch(/secret|old|example/);
});

it("starts the page again when a renewal belongs to someone else", async () => {
  store.claimTab("me");
  vi.spyOn(axios, "post").mockResolvedValue({ data: answer("other") });
  void refreshSession({ force: true });
  await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
});

it("sends nothing for the old account once another tab has switched", async () => {
  store.claimTab("me");
  store.storeSession(answer("other"));
  const adapter = vi.fn();
  void apiClient.post("/channels/c1/messages", {}, { adapter });
  await vi.waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  expect(adapter).not.toHaveBeenCalled();
});

it("does not sign in until the last sign-out has been answered", async () => {
  // Its answer clears the session cookies, whoever's they are by then
  let answerLogout!: (value: unknown) => void;
  const post = vi.spyOn(apiClient, "post").mockImplementation((url) =>
    url === "/auth/logout"
      ? new Promise((resolve) => (answerLogout = resolve))
      : Promise.resolve({ status: 200, data: answer("me") })
  );
  void postLogout();
  const login = postLogin("me", "pw");
  await Promise.resolve();
  expect(post).toHaveBeenCalledTimes(1);
  answerLogout({});
  await login;
  expect(post).toHaveBeenCalledTimes(2);
});
