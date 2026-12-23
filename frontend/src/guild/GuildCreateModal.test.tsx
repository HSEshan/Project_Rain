import { act, fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import GuildCreateModal from "./GuildCreateModal";
import { useGuildStore } from "./guildStore";
import { postCreateGuild } from "./apiClient";

vi.mock("./apiClient", () => ({ postCreateGuild: vi.fn() }));
vi.mock("../shared/channelStore", () => ({
  useChannelStore: () => ({ fetchUserChannels: vi.fn() }),
}));

it("finishing a dismissed creation keeps the reopened guild form intact", async () => {
  let finish!: () => void;
  vi.mocked(postCreateGuild).mockReturnValueOnce(new Promise(resolve => {
    finish = () => resolve({ data: { id: "first" } } as Awaited<ReturnType<typeof postCreateGuild>>);
  }));
  const store = useGuildStore.getState;
  store().setModalOpen(true);
  render(<GuildCreateModal />);
  const input = () => screen.getByPlaceholderText("Weekend Raiders");
  fireEvent.change(input(), { target: { value: "First" } });
  fireEvent.submit(input().closest("form")!);
  fireEvent.keyDown(document, { key: "Escape" });
  act(() => store().setModalOpen(true));
  fireEvent.change(input(), { target: { value: "Second" } });
  await act(async () => finish());
  expect(store().getGuild("first")).toBeDefined();
  expect(store().modalOpen).toBe(true);
  expect((input() as HTMLInputElement).value).toBe("Second");
});

it("enables the next form after successful creation", async () => {
  vi.mocked(postCreateGuild).mockResolvedValueOnce({
    data: { id: "created" },
  } as Awaited<ReturnType<typeof postCreateGuild>>);
  const store = useGuildStore.getState;
  store().setModalOpen(true);
  render(<GuildCreateModal />);
  const input = () => screen.getByPlaceholderText("Weekend Raiders") as HTMLInputElement;
  fireEvent.change(input(), { target: { value: "First" } });
  await act(async () => { fireEvent.submit(input().form!); });
  expect(store().modalOpen).toBe(false);
  act(() => store().setModalOpen(true));
  expect(input().disabled).toBe(false);
});
