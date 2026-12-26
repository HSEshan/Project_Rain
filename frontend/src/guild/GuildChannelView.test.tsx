import { act, render } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { useUiStore } from "../shared/uiStore";
import { Queries } from "../test/queries";
import GuildChannelView from "./GuildChannelView";

vi.mock("../messages/MessageView", () => ({ MessageView: () => null }));
vi.mock("../voice/VoiceChannelView", () => ({ default: () => null }));
vi.mock("./GuildMembersBar", () => ({ default: () => null }));

it("closes the members drawer when you leave the channel", () => {
  const { unmount } = render(
    <MemoryRouter initialEntries={["/guild/g/channel/c"]}>
      <Routes>
        <Route path="/guild/:guildId/channel/:channelId" element={<GuildChannelView />} />
      </Routes>
    </MemoryRouter>,
    { wrapper: Queries }
  );
  act(() => useUiStore.getState().setMembersOpen(true));
  unmount();
  expect(useUiStore.getState().membersOpen).toBe(false);
});
