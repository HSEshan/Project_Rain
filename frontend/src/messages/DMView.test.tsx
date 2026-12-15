import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { useChannelStore } from "../shared/channelStore";
import { useUserStore } from "../shared/userStore";
import { ChannelType } from "../shared/types";
import { useGroupDMStore } from "./groupDMStore";
import { DMView } from "./DMView";

vi.mock("../shared/channelApiClient", () => ({}));
vi.mock("../shared/userApiClient", () => ({ getUsers: vi.fn() }));
vi.mock("../voice/CallBar", () => ({ default: () => null, CallButton: () => null }));
vi.mock("./GroupDMPanel", () => ({ default: () => null }));
vi.mock("./MessageView", () => ({
  MessageView: ({ channelId }: { channelId: string }) => <div>Viewing {channelId}</div>,
}));

beforeEach(() => {
  useChannelStore.getState().reset();
  useGroupDMStore.getState().reset();
  useUserStore.getState().clearUsers();
});
afterEach(cleanup);

function openDM() {
  render(
    <MemoryRouter initialEntries={["/dm/group"]}>
      <Routes>
        <Route path="/dm/:dmId" element={<DMView />} />
        <Route path="/dm" element={<div>Inbox</div>} />
      </Routes>
    </MemoryRouter>
  );
  expect(screen.getByText("Viewing group")).toBeTruthy();
}

const group = { id: "group", type: ChannelType.GROUP_DM, created_at: "today" };

it("returns to /dm and forgets the roster when a displayed group disappears", async () => {
  useChannelStore.setState({ channelsStatus: "ready", channels: { group } });
  useGroupDMStore.getState().setMembers("group", []);
  openDM();
  act(() => useChannelStore.getState().removeChannel("group"));
  expect(await screen.findByText("Inbox")).toBeTruthy();
  expect(useGroupDMStore.getState().members.group).toBeUndefined();
});

it("stays on a new DM that has never appeared in the list", () => {
  useChannelStore.setState({ channelsStatus: "ready" });
  openDM();
});

it("waits for a ready list before treating a shown channel as gone", async () => {
  useChannelStore.getState().addChannel(group);
  openDM();
  act(() => useChannelStore.getState().removeChannel("group"));
  expect(screen.getByText("Viewing group")).toBeTruthy();
  act(() => useChannelStore.setState({ channelsStatus: "ready" }));
  expect(await screen.findByText("Inbox")).toBeTruthy();
});
