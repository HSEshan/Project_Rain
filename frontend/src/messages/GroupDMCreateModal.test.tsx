import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import GroupDMCreateModal from "./GroupDMCreateModal";
import { useUiStore } from "../shared/uiStore";
import { useFriendStore } from "../friends/friendStore";

const api = vi.hoisted(() => ({ createGroupDM: vi.fn(), addChannel: vi.fn() }));
vi.mock("../shared/channelApiClient", () => api);
vi.mock("../shared/channelStore", () => ({
  useChannelStore: () => ({ addChannel: api.addChannel, refreshChannel: vi.fn() }),
}));

function open() {
  useUiStore.getState().setGroupCreateOpen(true);
  render(<MemoryRouter><GroupDMCreateModal /></MemoryRouter>);
}

it("does not tell users to add friends when the list failed", () => {
  useFriendStore.setState({ friendsStatus: "error", fetchFriends: vi.fn() });
  open();
  expect(screen.getByText(/Could not load friends/)).toBeDefined();
});

it("a dismissed creation adds the group without closing the next form", async () => {
  let finish!: () => void;
  api.createGroupDM.mockReturnValueOnce(new Promise(resolve => {
    finish = () => resolve({ id: "group" });
  }));
  useFriendStore.setState({
    friends: [{ id: "1", username: "Sam" }, { id: "2", username: "Alex" }],
    friendsStatus: "ready", fetchFriends: vi.fn(),
  });
  open();
  fireEvent.click(screen.getByText("Sam"));
  fireEvent.click(screen.getByText("Alex"));
  fireEvent.click(screen.getByText(/Start group/));
  fireEvent.keyDown(document, { key: "Escape" });
  act(() => useUiStore.getState().setGroupCreateOpen(true));
  await act(async () => finish());
  expect(api.addChannel).toHaveBeenCalledWith({ id: "group" });
  expect(useUiStore.getState().groupCreateOpen).toBe(true);
});
