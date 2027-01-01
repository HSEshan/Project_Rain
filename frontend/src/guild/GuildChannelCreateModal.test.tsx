import { expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import GuildChannelCreateModal from "./GuildChannelCreateModal";
import { useGuildDialogs } from "./guildDialogs";
import { channelLists, seedChannels } from "../test/channels";

const create = vi.fn();
vi.mock("./apiClient", () => ({ postCreateGuildChannel: () => create() }));

it("starts with Text after cancelling a voice channel in another guild", () => {
  const open = useGuildDialogs.getState().setChannelModalGuildId;
  open("a");
  const view = render(<MemoryRouter><GuildChannelCreateModal /></MemoryRouter>);
  fireEvent.click(screen.getByText("Voice"));
  fireEvent.click(screen.getByText("Cancel"));
  act(() => open("b"));
  expect(screen.getByRole("button", { name: /Text/ }).getAttribute("aria-pressed")).toBe("true");
  view.unmount();
});

it("records a late creation without closing the next channel form", async () => {
  let finish!: () => void;
  const data = { id: "new", guild_id: "a" };
  create.mockReturnValue(new Promise((resolve) => { finish = () => resolve({ data }); }));
  seedChannels([]);
  const open = useGuildDialogs.getState().setChannelModalGuildId;
  open("a");
  const view = render(<MemoryRouter><GuildChannelCreateModal /></MemoryRouter>);
  const input = screen.getByLabelText("Channel name") as HTMLInputElement;
  fireEvent.change(input, { target: { value: "first" } });
  fireEvent.submit(input.form!);
  fireEvent.keyDown(document, { key: "Escape" });
  act(() => open("b"));
  await act(async () => finish());
  expect(channelLists()?.channels).toEqual([data]);
  expect(useGuildDialogs.getState().channelModalGuildId).toBe("b");
  view.unmount();
});
