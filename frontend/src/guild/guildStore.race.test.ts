import { expect, it, vi } from "vitest";
import { useGuildStore } from "./guildStore";
import type { Guild } from "./types";

const api = vi.hoisted(() => ({ getUserGuilds: vi.fn() }));
vi.mock("./apiClient", () => api);

it("a list requested before a guild was created does not remove it", async () => {
  const created = { id: "g" } as Guild;
  let finish!: (guilds: Guild[]) => void;
  api.getUserGuilds
    .mockReturnValueOnce(new Promise((r) => (finish = r)))
    .mockResolvedValueOnce([created]);
  const store = useGuildStore.getState;
  const fetching = store().fetchUserGuilds();
  store().addGuild(created);
  finish([]);
  await fetching;
  expect(store().guilds).toEqual([created]);
  expect(api.getUserGuilds).toHaveBeenCalledTimes(2);
});
