import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import GuildCreateModal from "./GuildCreateModal";
import { useGuildDialogs } from "./guildDialogs";
import { Queries } from "../test/queries";
import { guildFixture } from "../test/guild";
import { useGuilds } from "./queries";
import { getUserGuilds, postCreateGuild } from "./apiClient";

vi.mock("./apiClient", () => ({
  postCreateGuild: vi.fn(),
  getUserGuilds: vi.fn(async () => []),
}));
vi.mock("../shared/channelStore", () => ({
  useChannelStore: () => ({ fetchUserChannels: vi.fn() }),
}));

const Guilds = () => <p>{useGuilds().data?.map((guild) => guild.name).join()}</p>;

it("finishing a dismissed creation keeps the reopened guild form intact", async () => {
  let finish!: () => void;
  const first = guildFixture({ id: "first", name: "First guild" });
  vi.mocked(postCreateGuild).mockReturnValueOnce(new Promise(resolve => {
    finish = () => resolve({ data: first } as Awaited<ReturnType<typeof postCreateGuild>>);
  }));
  const store = useGuildDialogs.getState;
  store().setModalOpen(true);
  render(<><GuildCreateModal /><Guilds /></>, { wrapper: Queries });
  const input = () => screen.getByPlaceholderText("Weekend Raiders");
  fireEvent.change(input(), { target: { value: "First" } });
  fireEvent.submit(input().closest("form")!);
  fireEvent.keyDown(document, { key: "Escape" });
  act(() => store().setModalOpen(true));
  fireEvent.change(input(), { target: { value: "Second" } });
  vi.mocked(getUserGuilds).mockResolvedValue([first]);
  await act(async () => finish());
  expect(await screen.findByText("First guild")).toBeDefined();
  expect(store().modalOpen).toBe(true);
  expect((input() as HTMLInputElement).value).toBe("Second");
});

it("enables the next form after successful creation", async () => {
  vi.mocked(postCreateGuild).mockResolvedValueOnce({
    data: { id: "created" },
  } as Awaited<ReturnType<typeof postCreateGuild>>);
  const store = useGuildDialogs.getState;
  store().setModalOpen(true);
  render(<><GuildCreateModal /><Guilds /></>, { wrapper: Queries });
  const input = () => screen.getByPlaceholderText("Weekend Raiders") as HTMLInputElement;
  fireEvent.change(input(), { target: { value: "First" } });
  await act(async () => { fireEvent.submit(input().form!); });
  expect(store().modalOpen).toBe(false);
  act(() => store().setModalOpen(true));
  expect(input().disabled).toBe(false);
});
