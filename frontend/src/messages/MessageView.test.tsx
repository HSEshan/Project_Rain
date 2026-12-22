import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useMessageStore } from "../shared/messageStore";
import { useUserStore } from "../shared/userStore";
import { MessageView } from "./MessageView";

const socket = { send: vi.fn(), readyState: WebSocket.OPEN as number };
vi.mock("../utils/WebsocketProvider", () => ({
  useWebSocket: () => ({ getWs: () => socket }),
}));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "a", username: "Me" }) }),
}));

const fetchUsers = vi.fn();
beforeEach(() => {
  socket.readyState = WebSocket.OPEN;
  socket.send.mockClear();
  fetchUsers.mockClear();
  HTMLElement.prototype.scrollTo = vi.fn();
  useUserStore.setState({ fetchUsers });
  useMessageStore.setState({
    fetchChannelMessages: vi.fn(),
    getChannelMessages: (id) => [{
      id, sender_id: id, channel_id: id, content: "hello",
      created_at: "2026-01-01T00:00:00Z", seq: 1, change_seq: 1,
    }],
  });
});
afterEach(cleanup);

function compose() {
  render(<MessageView channelId="a" title="Chat" />);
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
  const view = render(<MessageView channelId="a" title="A" />);
  view.rerender(<MessageView channelId="b" title="B" />);
  expect(fetchUsers).toHaveBeenCalledWith(["b"]);
});

it("opens cached history immediately on channel change", () => {
  const view = render(<MessageView channelId="a" title="A" />);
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
  const view = render(chat);
  history.pop();
  view.rerender(<MessageView channelId="a" title="A" />);
  expect(HTMLElement.prototype.scrollTo).toHaveBeenCalledTimes(1);
  history.pop();
  view.rerender(<MessageView channelId="a" title="A" />);
  history.push({ ...first, id: "third", seq: 3 });
  view.rerender(<MessageView channelId="a" title="A" />);
  expect(HTMLElement.prototype.scrollTo).toHaveBeenCalledTimes(2);
});

it("resets a tall composer when switching to an empty draft", () => {
  const view = render(<MessageView channelId="a" title="A" />);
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
