import { fireEvent, render, screen } from "@testing-library/react";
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
