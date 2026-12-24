import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { notify } from "../test/notify";
import { emitResync } from "../shared/resync";
import { useGroupDMStore } from "./groupDMStore";

const getChannelMembers = vi.hoisted(() => vi.fn());
vi.mock("../shared/channelApiClient", () => ({ getChannelMembers }));

const store = useGroupDMStore.getState;
const roster = [{ user_id: "1", username: "Sam", is_owner: true }];

beforeEach(() => {
  store().reset();
  getChannelMembers.mockReset().mockResolvedValue(roster);
});
afterEach(() => { vi.restoreAllMocks(); });

it("refreshes only a cached group, and reads once more for changes during a read", async () => {
  store().setMembers("a", []);
  store().setMembers("b", []);
  notify({ action: "group_dm_updated", channel_id: "a" });
  notify({ action: "group_dm_updated", channel_id: "a" });
  expect(store().loading.a).toBe(true);
  await vi.waitFor(() => expect(store().getMembers("a")).toEqual(roster));
  expect(store().loading.a).toBe(false);
  expect(store().getMembers("b")).toEqual([]);
  // The second change may be newer than what the first read returned
  expect(getChannelMembers.mock.calls).toEqual([["a"], ["a"]]);
});

it("reads again when a change arrives during the first load", async () => {
  let answer!: (members: unknown[]) => void;
  getChannelMembers.mockReturnValueOnce(new Promise((resolve) => { answer = resolve; }));
  const load = store().fetchMembers("a");
  for (let i = 0; i < 3; i++) notify({ action: "group_dm_updated", channel_id: "a" });
  answer([]);
  await load;
  expect(store().getMembers("a")).toEqual(roster);
  expect(getChannelMembers).toHaveBeenCalledTimes(2);
});

it("drops an answer that arrives after signing out", async () => {
  let answer!: (members: unknown[]) => void;
  getChannelMembers.mockReturnValueOnce(new Promise((resolve) => { answer = resolve; }));
  const load = store().fetchMembers("a");
  store().reset();
  answer(roster);
  await load;
  expect(store().members).toEqual({});
});

it("ignores missing ids, unseen groups and unrelated actions", () => {
  store().setMembers("a", []);
  notify({ action: "group_dm_updated" });
  notify({ action: "group_dm_updated", channel_id: "b" });
  notify({ action: "guild_updated", channel_id: "a" });
  expect(getChannelMembers).not.toHaveBeenCalled();
});

it("resyncs every roster except forgotten ones", async () => {
  for (const id of ["a", "b", "c"]) store().setMembers(id, []);
  store().forget("b");
  emitResync();
  await vi.waitFor(() => expect(store().members).toEqual({ a: roster, c: roster }));
  expect(getChannelMembers).toHaveBeenCalledTimes(2);
});

it("retains the roster after a failure and allows a retry", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  store().setMembers("a", roster);
  getChannelMembers.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce([]);
  await store().fetchMembers("a");
  expect(store().getMembers("a")).toEqual(roster);
  await store().fetchMembers("a");
  expect(store().getMembers("a")).toEqual([]);
});

it("retries a pending change even if the first load fails", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  getChannelMembers.mockRejectedValueOnce(new Error("offline"));
  const load = store().fetchMembers("a");
  notify({ action: "group_dm_updated", channel_id: "a" });
  await load;
  expect(store().getMembers("a")).toEqual(roster);
});
