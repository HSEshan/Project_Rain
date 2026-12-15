import { expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import InvitePage from "./InvitePage";

const api = vi.hoisted(() => ({
  getInviteLinkPreview: vi.fn(),
  postAcceptInviteLink: vi.fn(),
  getUserGuilds: vi.fn().mockResolvedValue([]),
}));
vi.mock("./apiClient", () => api);
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ isAuthenticated: true, isLoading: false }),
}));
vi.mock("../shared/Avatar", () => ({ default: () => null }));

const open = () =>
  render(
    <MemoryRouter initialEntries={["/invite/a"]}>
      <Link to="/invite/b">next</Link>
      <Routes>
        <Route path="/invite/:code" element={<InvitePage />} />
        <Route path="/guild/:id" element={<p>in the guild</p>} />
      </Routes>
    </MemoryRouter>
  );

it("offers nothing to join until the new link's guild is shown", async () => {
  api.getInviteLinkPreview
    .mockResolvedValueOnce({ guild_name: "Alpha", member_count: 1 })
    .mockReturnValueOnce(new Promise(() => {}));
  open();
  await screen.findByText("Alpha");
  fireEvent.click(screen.getByText("next"));
  expect(api.getInviteLinkPreview).toHaveBeenLastCalledWith("b");
  expect(screen.queryByText("Alpha")).toBeNull();
  expect(screen.queryByText("Join guild")).toBeNull();
});

it("goes to the guild after joining, but not from a link already left", async () => {
  api.getInviteLinkPreview.mockResolvedValue({ guild_name: "Alpha", member_count: 1 });
  let finish!: (joined: { guild_id: string }) => void;
  api.postAcceptInviteLink.mockReturnValueOnce(new Promise((r) => (finish = r)));
  open();
  fireEvent.click(await screen.findByText("Join guild"));
  fireEvent.click(screen.getByText("next"));
  await act(async () => finish({ guild_id: "a" }));
  expect(screen.queryByText("in the guild")).toBeNull();

  api.postAcceptInviteLink.mockResolvedValueOnce({ guild_id: "b" });
  fireEvent.click(await screen.findByText("Join guild"));
  await screen.findByText("in the guild");
});
