import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import GuildInviteModal from "./GuildInviteModal";
import { useGuildDialogs } from "./guildDialogs";
import { queryClient } from "../shared/queryClient";
import { Queries } from "../test/queries";

const invite = vi.fn();
const list = vi.fn();
const create = vi.fn();
const row = { code: "new", uses: 0, max_uses: null, expires_at: null };
vi.mock("./apiClient", () => ({
  getUserGuilds: async () => [],
  getGuildMembers: async () => [],
  postGuildInvite: () => invite(),
  getInviteLinks: () => list(),
  deleteInviteLink: async () => {},
  postInviteLink: () => create(),
}));

vi.mock("../friends/apiClient", () => ({ getFriends: async () => [] }));

const open = useGuildDialogs.getState().setInviteModalGuildId;
function showForm() {
  open("a");
  render(<GuildInviteModal />, { wrapper: Queries });
}

function typeName(value: string) {
  const input = screen.getByLabelText("Invite by username") as HTMLInputElement;
  fireEvent.change(input, { target: { value } });
  return input;
}

afterEach(() => {
  cleanup();
  open(null);
});

it.each([false, true])("preserves a newer username while inviting (switch guild %s)", async (switchGuild) => {
  let finish!: () => void;
  invite.mockReturnValue(new Promise<void>((resolve) => { finish = resolve; }));
  list.mockResolvedValue([]);
  showForm();
  fireEvent.submit(typeName("first").form!);
  if (switchGuild) {
    fireEvent.keyDown(document, { key: "Escape" });
    act(() => open("b"));
  }
  const input = typeName("second");
  await act(async () => finish());
  expect(input.value).toBe("second");
  expect(!!screen.queryByText("Invited first")).toBe(!switchGuild);
});

it.each(["empty", "duplicate", "revoked"])("reconciles a late %s list after creation", async (scenario) => {
  create.mockResolvedValue(row);
  let finish!: () => void;
  list.mockReturnValue(new Promise((resolve) => {
    finish = () => resolve(scenario === "empty" ? [] : [row]);
  }));
  showForm();
  await act(async () => { fireEvent.click(screen.getByText("Create")); });
  expect(screen.getByDisplayValue(/invite\/new$/)).toBeTruthy();
  if (scenario === "revoked") {
    await act(async () => { fireEvent.click(screen.getByLabelText("Revoke link")); });
  }
  await act(async () => finish());
  expect(screen.queryAllByDisplayValue(/invite\/new$/)).toHaveLength(scenario === "revoked" ? 0 : 1);
});

it("ignores whitespace and clears an unchanged username after success", async () => {
  invite.mockReset().mockResolvedValue(undefined);
  list.mockResolvedValue([]);
  showForm();
  fireEvent.submit(typeName("  ").form!);
  expect(invite).not.toHaveBeenCalled();
  const input = typeName("first");
  await act(async () => { fireEvent.submit(input.form!); });
  expect(input.value).toBe("");
});

it.each([false, true])("handles the list showing a committed POST before its response (revoke %s)", async (revoke) => {
  let finish!: () => void;
  create.mockReturnValue(new Promise((resolve) => { finish = () => resolve(row); }));
  list.mockResolvedValue([row]);
  showForm();
  await act(async () => { fireEvent.click(screen.getByText("Create")); });
  expect(screen.getByDisplayValue(/invite\/new$/)).toBeTruthy();
  if (revoke) {
    await act(async () => { fireEvent.click(screen.getByLabelText("Revoke link")); });
  }
  await act(async () => finish());
  expect(screen.queryAllByDisplayValue(/invite\/new$/)).toHaveLength(revoke ? 0 : 1);
});

it("does not offer a friend before membership is known", async () => {
  queryClient.clear();
  queryClient.setQueryData(["friends", "list"], [{ id: "1", username: "Sam" }]);
  list.mockResolvedValue([]);
  showForm();
  expect(screen.queryByText("Sam")).toBeNull();
  expect(await screen.findByText("Sam")).toBeTruthy();
});

it("clears copy feedback timers when the dialog closes", async () => {
  list.mockResolvedValue([row]);
  vi.stubGlobal("navigator", { clipboard: { writeText: vi.fn() } });
  vi.useFakeTimers();
  try {
    await act(async () => showForm());
    await act(async () => { fireEvent.click(screen.getByLabelText("Copy link")); });
    act(() => open(null));
    // The friends list's own clean-up timer is not the dialog's
    queryClient.clear();
    // jsdom reports a focus change through a zero-delay timer of its own
    vi.advanceTimersByTime(0);
    expect(vi.getTimerCount()).toBe(0);
  } finally {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  }
});
