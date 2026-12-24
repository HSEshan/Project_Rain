import { signedOut } from "../auth/apiClient";
import type { SessionAnswer } from "../auth/sessionStore";
import apiClient from "../utils/apiClientBase";

export type DemoStatus = {
  enabled: boolean;
  /** False when the API did not answer at all, as opposed to answering "no demo". */
  reachable: boolean;
  username?: string | null;
  notice?: string | null;
};

/**
 * Whether this deployment offers a demo account, and whether the API answered.
 *
 * Asked before the button is rendered, so a private deployment shows nothing
 * rather than a control that fails when clicked. The landing page's status
 * pill reads `reachable` from the same request, so it states what it saw.
 */
export const getDemoStatus = async (): Promise<DemoStatus> => {
  try {
    const res = await apiClient.get<Omit<DemoStatus, "reachable">>("/demo/status");
    return { ...res.data, reachable: true };
  } catch {
    return { enabled: false, reachable: false };
  }
};

/**
 * Reset the shared demo account and sign in to it. Throws the request's
 * own error, so `errorText` can word a 429 or a 503 from the server's detail.
 */
export const postDemoLogin = async (): Promise<SessionAnswer> => {
  await signedOut();
  const res = await apiClient.post<SessionAnswer>("/demo/login");
  return res.data;
};
