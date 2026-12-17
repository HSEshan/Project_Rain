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
