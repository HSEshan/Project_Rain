import { GuildMemberStatus } from "../generated/api";
import { Profiler } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useMessageStore } from "../shared/messageStore";
import { useUserStore } from "../shared/userStore";
import { sendUnseen } from "../shared/unseenMessages";
import { MessageView } from "./MessageView";
import { seedChannels } from "../test/channels";
import type { Channel } from "../shared/types";
import { Queries } from "../test/queries";
import { GuildMemberRole } from "../guild/types";
import { adminView, guildFixture, memberView, seedGuilds, seedMembers } from "../test/guild";

const socket = { send: vi.fn(), readyState: WebSocket.OPEN as number };
vi.mock("../realtime/WebsocketProvider", () => ({
  useWebSocket: () => ({ getWs: () => socket }),
}));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "a", username: "Me" }) }),
}));

const remove = vi.fn();
vi.mock("../shared/messageApiClient", () => ({ deleteMessage: (id: string) => remove(id) }));

const fetchUsers = vi.fn();
beforeEach(() => {
  socket.readyState = WebSocket.OPEN;
  sendUnseen(socket as unknown as WebSocket, true);
  socket.send.mockClear();
  fetchUsers.mockClear();
  remove.mockReset();
  HTMLElement.prototype.scrollTo = vi.fn();
  useUserStore.setState({ fetchUsers });
  useMessageStore.setState({
    fetchChannelMessages: vi.fn(),
    getChannelMessages: (id) => [{
      id, sender_id: id, channel_id: id, content: "hello",
      created_at: "2026-01-01T00:00:00Z", seq: 1, change_seq: 1,
      attachments: [], edited_at: null, deleted_at: null,
    }],
  });
});
afterEach(cleanup);

function compose() {
  render(<MessageView channelId="a" title="Chat" />, { wrapper: Queries });
  const input = screen.getByLabelText("Message Chat");
  fireEvent.change(input, { target: { value: "draft" } });
  return input;
}

it("lets the IME confirm a candidate before Enter sends", () => {
  const input = compose();
  fireEvent.keyDown(input, { key: "Enter", isComposing: true });
  expect(socket.send).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: "Enter" });
  expect(socket.send).toHaveBeenCalledTimes(1);
});

it("keeps the editor open on IME Enter and Escape", () => {
  compose();
  fireEvent.click(screen.getByLabelText("Edit message"));
  const editor = screen.getByLabelText("Edit message");
  for (const key of ["Enter", "Escape"]) {
    fireEvent.keyDown(editor, { key, isComposing: true });
    expect(screen.getByLabelText("Edit message")).toBe(editor);
  }
});

it("retains the draft if the socket closes just before sending", () => {
  const input = compose();
  socket.readyState = WebSocket.CLOSING;
  fireEvent.keyDown(input, { key: "Enter" });
  expect((input as HTMLTextAreaElement).value).toBe("draft");
  expect(socket.send).not.toHaveBeenCalled();
});

it("loads authors when switching between equally long histories", () => {
  const view = render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
  view.rerender(<MessageView channelId="b" title="B" />);
  expect(fetchUsers).toHaveBeenCalledWith(["b"]);
});

it("opens cached history immediately on channel change", () => {
  const view = render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
  view.rerender(<MessageView channelId="b" title="B" />);
  expect(HTMLElement.prototype.scrollTo).toHaveBeenCalledTimes(2);
  expect(HTMLElement.prototype.scrollTo).toHaveBeenLastCalledWith({
    top: 0, behavior: undefined,
  });
});

it("does not jump to the bottom when the newest message is deleted", () => {
  const first = useMessageStore.getState().getChannelMessages("a")[0];
  const history = [first, { ...first, id: "second", seq: 2 }];
  useMessageStore.setState({ getChannelMessages: () => [...history] });
  const chat = <MessageView channelId="a" title="A" />;
  render(chat, { wrapper: Queries });
  history.pop();
  act(() => useMessageStore.setState({ getChannelMessages: () => [...history] }));
  expect(HTMLElement.prototype.scrollTo).toHaveBeenCalledTimes(1);
  history.pop();
  act(() => useMessageStore.setState({ getChannelMessages: () => [...history] }));
  history.push({ ...first, id: "third", seq: 3 });
  act(() => useMessageStore.setState({ getChannelMessages: () => [...history] }));
  expect(HTMLElement.prototype.scrollTo).toHaveBeenCalledTimes(2);
});

it("resets a tall composer when switching to an empty draft", () => {
  const view = render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
  const input = screen.getByLabelText("Message A");
  Object.defineProperty(input, "scrollHeight", { value: 200 });
  fireEvent.change(input, { target: { value: "line\n".repeat(12) } });
  expect(input.style.height).toBe("160px");
  view.rerender(<MessageView channelId="b" title="B" />);
  expect(screen.getByLabelText("Message B").style.height).toBe("");
});

it("keeps the picker open during IME Escape and closes it before cancelling an edit", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  try {
    compose();
    fireEvent.click(screen.getByLabelText("Edit message"));
    const editor = screen.getByLabelText("Edit message");
    fireEvent.change(editor, { target: { value: "unsaved" } });
    fireEvent.click(screen.getAllByLabelText("Emoji")[0]);
    const search = screen.getByLabelText("Search emoji");
    fireEvent.keyDown(search, { key: "Escape", isComposing: true });
    expect(search.isConnected).toBe(true);
    // Nor does the Enter that confirms a composition pick the first result.
    const composer = screen.getByLabelText<HTMLTextAreaElement>(/^Message /);
    const before = composer.value;
    fireEvent.change(search, { target: { value: "smile" } });
    fireEvent.keyDown(search, { key: "Enter", isComposing: true });
    expect(composer.value).toBe(before);
    expect(editor).toHaveProperty("value", "unsaved");
    // Shift+Tab back through the trigger to the editor.
    editor.focus();
    fireEvent.keyDown(editor, { key: "Escape" });
    expect(search.isConnected).toBe(false);
    expect(editor.isConnected).toBe(true);
    fireEvent.keyDown(editor, { key: "Escape" });
    expect(editor.isConnected).toBe(false);
  } finally {
    vi.unstubAllGlobals();
  }
});

const message = (id: string, seq: number, sender_id = "other") => ({
  id, sender_id, channel_id: "a", content: id,
  created_at: "2026-01-01T00:00:00Z", seq, change_seq: seq,
  attachments: [], edited_at: null, deleted_at: null,
});

it("leaves someone reading further up where they are when a message arrives", () => {
  const history = [message("one", 1)];
  useMessageStore.setState({ getChannelMessages: () => [...history] });
  render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
  const list = screen.getByText("one").closest<HTMLElement>(".overflow-y-auto")!;
  Object.defineProperties(list, {
    scrollHeight: { value: 2000, configurable: true },
    clientHeight: { value: 500, configurable: true },
  });
  const scrolls = () => vi.mocked(HTMLElement.prototype.scrollTo).mock.calls.length;
  const arrive = (next: ReturnType<typeof message>) => {
    history.push(next);
    act(() => useMessageStore.setState({ getChannelMessages: () => [...history] }));
  };
  expect(scrolls()).toBe(1);

  const scrollTo = (top: number) => {
    list.scrollTop = top;
    fireEvent.scroll(list);
  };
  scrollTo(1500);
  scrollTo(600);
  arrive(message("two", 2));
  expect(scrolls()).toBe(1);
  const hint = screen.getByRole("button", { name: "New messages" });
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  try {
    fireEvent.click(hint);
    expect(HTMLElement.prototype.scrollTo).toHaveBeenLastCalledWith({
      top: 2000, behavior: "instant",
    });
  } finally {
    vi.unstubAllGlobals();
  }
  scrollTo(1500);
  expect(hint.isConnected).toBe(false);
  scrollTo(600);
  vi.mocked(HTMLElement.prototype.scrollTo).mockClear();
  // Your own message is one you want to see land
  arrive(message("three", 3, "a"));
  expect(scrolls()).toBe(1);
  expect(screen.queryByText("New messages")).toBeNull();

  scrollTo(1500);
  arrive(message("four", 4));
  expect(scrolls()).toBe(2);
  // On its way down to that one when the next lands: keep following
  Object.defineProperty(list, "scrollHeight", { value: 2600, configurable: true });
  scrollTo(1600);
  arrive(message("five", 5));
  expect(scrolls()).toBe(3);
});

it("stays at the newest message when the list gets shorter", () => {
  let resized!: () => void;
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized = callback; }
    observe() {}
    disconnect() {}
  });
  try {
    render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
    const list = screen.getByText("hello").closest<HTMLElement>(".overflow-y-auto")!;
    Object.defineProperty(list, "scrollHeight", { value: 2000 });
    resized();
    expect(list.scrollTop).toBe(2000);
    fireEvent.scroll(list);
    list.scrollTop = 300;
    fireEvent.scroll(list);
    resized();
    expect(list.scrollTop).toBe(300);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("does not animate the scroll for someone who asked for less motion", () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce") }));
  try {
    const history = [message("one", 1)];
    useMessageStore.setState({ getChannelMessages: () => [...history] });
    render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
    history.push(message("two", 2));
    act(() => useMessageStore.setState({ getChannelMessages: () => [...history] }));
    expect(HTMLElement.prototype.scrollTo).toHaveBeenLastCalledWith({
      top: 0, behavior: undefined,
    });
  } finally {
    vi.unstubAllGlobals();
  }
});

it("sends one delete however often the button is pressed", () => {
  remove.mockReturnValue(new Promise(() => {}));
  render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
  fireEvent.click(screen.getByLabelText("Delete message"));
  fireEvent.click(screen.getByText("Delete"));
  fireEvent.click(screen.getByText("Delete"));
  expect(remove).toHaveBeenCalledTimes(1);
});

it.each([
  ["an admin, on a member's message", adminView, true, true],
  ["an admin, on another admin's", adminView, false, false],
  ["a member", memberView, false, false],
])("offers to delete someone else's message: %s", (_, view, below_me, offered) => {
  seedChannels([{ id: "b", guild_id: "g" } as Channel]);
  seedGuilds([guildFixture(view)]);
  seedMembers("g", [{ guild_id: "g", user_id: "b", status: GuildMemberStatus.ACTIVE, role: GuildMemberRole.MEMBER, below_me }]);
  render(<MessageView channelId="b" title="B" />, { wrapper: Queries });
  expect(screen.queryByLabelText("Delete message") !== null).toBe(offered);
});

it("moves focus to the composer when an edit is cancelled", () => {
  render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
  fireEvent.click(screen.getByLabelText("Edit message"));
  fireEvent.keyDown(screen.getByLabelText("Edit message"), { key: "Escape" });
  expect(document.activeElement).toBe(screen.getByLabelText("Message A"));
});

it("returns focus to the emoji button when Escape closes the picker", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  try {
    render(<MessageView channelId="a" title="A" />, { wrapper: Queries });
    const button = screen.getByRole("button", { name: "Emoji" });
    fireEvent.click(button);
    const search = screen.getByLabelText("Search emoji");
    expect(document.activeElement).toBe(search);
    fireEvent.keyDown(search, { key: "Escape" });
    expect(document.activeElement).toBe(button);
  } finally {
    vi.unstubAllGlobals();
  }
});

function renderHistory() {
  const history = Array.from({ length: 50 }, (_, i) => message(String(i), i + 1));
  useMessageStore.setState({ getChannelMessages: () => [...history] });
  const commits = vi.fn();
  render(
    <Profiler id="chat" onRender={commits}>
      <MessageView channelId="a" title="Chat" />
    </Profiler>,
    { wrapper: Queries }
  );
  commits.mockClear();
  return { history, commits };
}

it("does not format history again on a draft change", () => {
  renderHistory();
  const format = vi.spyOn(Date.prototype, "toLocaleTimeString");
  try {
    fireEvent.change(screen.getByLabelText("Message Chat"), { target: { value: "x" } });
    expect(format).toHaveBeenCalledTimes(0);
  } finally {
    format.mockRestore();
  }
});

it("formats only the changed row on an edit", () => {
  const { history } = renderHistory();
  const format = vi.spyOn(Date.prototype, "toLocaleTimeString");
  try {
    history[12] = { ...history[12], content: "updated" };
    act(() => useMessageStore.setState({ getChannelMessages: () => [...history] }));
    expect(screen.getByText("updated")).toBeTruthy();
    expect(format).toHaveBeenCalledTimes(1);
  } finally {
    format.mockRestore();
  }
});

it("skips commits for another channel's history status", () => {
  const { commits } = renderHistory();
  act(() => useMessageStore.setState({ status: { b: "loading" } }));
  expect(commits).toHaveBeenCalledTimes(0);
});

it("skips unrelated profile updates but refreshes a visible author", () => {
  const { commits } = renderHistory();
  act(() => useUserStore.getState().mergeUsers([{ id: "b", username: "Bee" }]));
  expect(commits).toHaveBeenCalledTimes(0);
  act(() => useUserStore.getState().mergeUsers([{ id: "other", username: "Ada" }]));
  expect(screen.getByText("Ada")).toBeTruthy();
});

it("does not read the entire channel again while typing", () => {
  renderHistory();
  const read = vi.spyOn(useMessageStore.getState(), "getChannelMessages");
  try {
    fireEvent.change(screen.getByLabelText("Message Chat"), { target: { value: "x" } });
    expect(read).toHaveBeenCalledTimes(0);
  } finally {
    read.mockRestore();
  }
});

it("shows what is held before asking for more, even after a failed request", () => {
  const history = Array.from({ length: 120 }, (_, i) => message(String(i + 1), i + 1));
  const fetchOlderMessages = vi.fn();
  useMessageStore.setState({
    getChannelMessages: () => history,
    fetchOlderMessages,
    status: { a: "ready" },
    older: { a: null },
    olderStatus: { a: "error" },
  });
  render(<MessageView channelId="a" title="Chat" />, { wrapper: Queries });
  // An empty page to jsdom, so it keeps filling until all is shown
  expect(screen.getByText("1")).toBeTruthy();
  expect(screen.getByText("This is the beginning of Chat")).toBeTruthy();
  expect(fetchOlderMessages).not.toHaveBeenCalled();
});

it("scrolling near the top shows older messages without moving the reader", () => {
  const history = Array.from({ length: 120 }, (_, i) => message(String(i + 1), i + 1));
  useMessageStore.setState({
    getChannelMessages: () => history,
    status: { a: "loading" }, // so it does not fill the page by itself
    older: { a: null },
  });
  render(<MessageView channelId="a" title="Chat" />, { wrapper: Queries });
  expect(screen.queryByText("70")).toBeNull();
  expect(screen.queryByText(/beginning of/)).toBeNull();
  const list = screen.getByText("71").closest<HTMLElement>(".overflow-y-auto")!;
  Object.defineProperties(list, {
    // 40 px a message
    scrollHeight: { get: () => list.querySelectorAll(".group").length * 40 },
    clientHeight: { value: 500 },
  });
  list.scrollTop = 300;
  fireEvent.scroll(list);
  expect(screen.getByText("21")).toBeTruthy();
  expect(list.scrollTop).toBe(300 + 50 * 40);
});

it("loads authors when a reload replaces as many messages as were shown", () => {
  let history = Array.from({ length: 120 }, (_, i) => message(String(i + 1), i + 1));
  useMessageStore.setState({
    getChannelMessages: () => history,
    status: { a: "loading" }, // so it does not fill the page by itself
  });
  render(<MessageView channelId="a" title="Chat" />, { wrapper: Queries });
  history = Array.from({ length: 50 }, (_, i) => message(String(i + 500), i + 500, "new"));
  act(() => useMessageStore.setState({ cursor: { a: 549 } }));
  expect(screen.getByText("549")).toBeTruthy();
  expect(fetchUsers).toHaveBeenLastCalledWith(["new"]);
});
