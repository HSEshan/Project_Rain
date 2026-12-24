import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import GroupDMPanel from "./GroupDMPanel";

vi.mock("./groupDMStore", () => ({
  useGroupDMStore: () => ({ getMembers: () => [], fetchMembers: vi.fn() }),
}));
vi.mock("../shared/channelStore", () => ({
  useChannelStore: () => ({ getChannel: () => ({ name: "Weekend" }) }),
}));
vi.mock("../friends/friendStore", () => ({
  useFriendStore: () => ({ friends: [], fetchFriends: vi.fn() }),
}));

it("discards a cancelled group rename", () => {
  render(<MemoryRouter><GroupDMPanel channelId="g" onClose={vi.fn()} /></MemoryRouter>);
  fireEvent.click(screen.getByText("Rename group"));
  fireEvent.change(screen.getByPlaceholderText("Group name"), { target: { value: "Discard" } });
  fireEvent.click(screen.getByText("Cancel"));
  fireEvent.click(screen.getByText("Rename group"));
  expect((screen.getByPlaceholderText("Group name") as HTMLInputElement).value).toBe("Weekend");
});

it("closes on Escape when it is a drawer over the chat", () => {
  const onClose = vi.fn();
  render(<MemoryRouter><GroupDMPanel channelId="g" onClose={onClose} /></MemoryRouter>);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(onClose).toHaveBeenCalledOnce();
});

const leave = vi.fn(() => new Promise(() => {}));
vi.mock("../shared/channelApiClient", () => ({ leaveGroupDM: () => leave() }));

it("asks before leaving the named group", () => {
  render(<MemoryRouter><GroupDMPanel channelId="g" onClose={vi.fn()} /></MemoryRouter>);
  fireEvent.click(screen.getByText("Leave group"));
  expect(leave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Cancel"));
  expect(leave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("Leave group"));
  const dialog = screen.getByRole("dialog", { name: /Weekend/ });
  fireEvent.click(within(dialog).getByText("Leave group"));
  expect(leave).toHaveBeenCalledOnce();
});
