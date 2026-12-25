import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import GroupDMCreateModal from "./GroupDMCreateModal";
import { useUiStore } from "../shared/uiStore";
import { Queries } from "../test/queries";

const api = vi.hoisted(() => ({ createGroupDM: vi.fn(), addChannel: vi.fn() }));
const friends = vi.hoisted(() => ({ getFriends: vi.fn() }));
vi.mock("../friends/apiClient", () => friends);
vi.mock("../shared/channelApiClient", () => api);
vi.mock("../shared/channelStore", () => ({
  useChannelStore: () => ({ addChannel: api.addChannel, refreshChannel: vi.fn() }),
}));

function open() {
  useUiStore.getState().setGroupCreateOpen(true);
  render(<MemoryRouter><GroupDMCreateModal /></MemoryRouter>, { wrapper: Queries });
}

it("does not tell users to add friends when the list failed", async () => {
  friends.getFriends.mockRejectedValue(new Error("offline"));
  open();
  expect(await screen.findByText(/Could not load friends/)).toBeDefined();
});

it("reads the friends list again each time it opens", async () => {
  friends.getFriends.mockResolvedValue([{ id: "1", username: "Sam" }]);
  open();
  await screen.findByText("Sam");
  act(() => useUiStore.getState().setGroupCreateOpen(false));
  friends.getFriends.mockResolvedValue([{ id: "2", username: "Alex" }]);
  act(() => useUiStore.getState().setGroupCreateOpen(true));
  expect(await screen.findByText("Alex")).toBeDefined();
});

it("a dismissed creation adds the group without closing the next form", async () => {
  let finish!: () => void;
  api.createGroupDM.mockReturnValueOnce(new Promise(resolve => {
    finish = () => resolve({ id: "group" });
  }));
  friends.getFriends.mockResolvedValue([
    { id: "1", username: "Sam" }, { id: "2", username: "Alex" },
  ]);
  open();
  fireEvent.click(await screen.findByText("Sam"));
  fireEvent.click(screen.getByText("Alex"));
  fireEvent.click(screen.getByText(/Start group/));
  fireEvent.keyDown(document, { key: "Escape" });
  act(() => useUiStore.getState().setGroupCreateOpen(true));
  await act(async () => finish());
  expect(api.addChannel).toHaveBeenCalledWith({ id: "group" });
  expect(useUiStore.getState().groupCreateOpen).toBe(true);
});
