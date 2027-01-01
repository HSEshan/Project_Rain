import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import GuildCreateModal from "../guild/GuildCreateModal";
import GuildChannelCreateModal from "../guild/GuildChannelCreateModal";
import GroupDMCreateModal from "../messages/GroupDMCreateModal";
import { useGuildDialogs } from "../guild/guildDialogs";
import { guildKeys } from "../guild/queries";
import { channelLists, seedChannels } from "../test/channels";
import { Queries } from "../test/queries";
import apiClient from "./apiClientBase";
import { queryClient } from "./queryClient";
import { resetAllStores } from "./resetStores";
import { useUiStore } from "./uiStore";

const original = apiClient.defaults.adapter;
afterEach(() => {
  apiClient.defaults.adapter = original;
  resetAllStores();
});

it.each(["guild", "channel", "group"])(
  "ignores a late %s creation after switching accounts",
  async (kind) => {
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => { finish = resolve; });
    const sent = vi.fn();
    apiClient.defaults.adapter = async (config) => {
      if (config.method === "post") {
        sent();
        await pending;
      }
      return { config, status: 200, statusText: "OK", headers: {},
        data: config.method === "post" ? { id: "old" } : [] };
    };
    queryClient.setQueryData(["friends", "list"], [
      { id: "1", username: "Alice" }, { id: "2", username: "Bob" },
    ]);
    useGuildDialogs.setState({
      modalOpen: kind === "guild",
      channelModalGuildId: kind === "channel" ? "g" : null,
    });
    useUiStore.setState({ groupCreateOpen: kind === "group" });
    const page = render(
      <MemoryRouter>
        <GuildCreateModal />
        <GuildChannelCreateModal />
        <GroupDMCreateModal />
      </MemoryRouter>, { wrapper: Queries }
    );
    if (kind === "group") {
      fireEvent.click(screen.getByText("Alice"));
      fireEvent.click(screen.getByText("Bob"));
      fireEvent.click(screen.getByText(/Start group/));
    } else {
      const input = screen.getAllByRole("textbox")[0];
      fireEvent.change(input, { target: { value: "example" } });
      fireEvent.submit(input.closest("form")!);
    }
    await waitFor(() => expect(sent).toHaveBeenCalledOnce());
    page.unmount();
    resetAllStores();
    seedChannels([]);
    queryClient.setQueryData(guildKeys.list, []);
    await act(async () => { finish(); });
    expect(queryClient.getQueryData(guildKeys.list)).toEqual([]);
    expect(channelLists()).toEqual({ channels: [], participants: {} });
    expect(useGuildDialogs.getState()).toMatchObject(useGuildDialogs.getInitialState());
    expect(useUiStore.getState()).toMatchObject({ groupCreateOpen: false, addFriendOpen: false });
  }
);
