import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { seedChannels } from "../test/channels";
import { dropChannel } from "../shared/channelQueries";
import { queryClient } from "../shared/queryClient";
import { Queries } from "../test/queries";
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
    </MemoryRouter>,
    { wrapper: Queries }
  );
  expect(screen.getByText("Viewing group")).toBeTruthy();
}

const group = {
  id: "group", type: ChannelType.GROUP_DM, created_at: "today",
  name: null, description: null, owner_id: null, guild_id: null,
};

it("returns to /dm and forgets the roster when a displayed group disappears", async () => {
  seedChannels([group]);
  useGroupDMStore.getState().setMembers("group", []);
  openDM();
  act(() => void dropChannel("group"));
  expect(await screen.findByText("Inbox")).toBeTruthy();
  expect(useGroupDMStore.getState().members.group).toBeUndefined();
});

it("stays on a new DM that has never appeared in the list", () => {
  seedChannels([]);
  openDM();
});

it("waits for a list before treating a shown channel as gone", async () => {
  seedChannels([group]);
  openDM();
  await act(async () => void queryClient.resetQueries());
  expect(screen.getByText("Viewing group")).toBeTruthy();
  act(() => void seedChannels([]));
  expect(await screen.findByText("Inbox")).toBeTruthy();
});
