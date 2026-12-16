import { expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import ProfileBio from "./ProfileBio";
import type { UserProfile } from "./apiClient";

const api = vi.hoisted(() => ({ updateMyProfile: vi.fn(), BIO_MAX_LENGTH: 190 }));
vi.mock("./apiClient", () => api);
vi.mock("./profileStore", () => ({ useProfileStore: () => vi.fn() }));

it("does not take typing while a save is on its way", async () => {
  let finish!: (profile: object) => void;
  api.updateMyProfile.mockReturnValue(new Promise((r) => (finish = r)));
  render(<ProfileBio editable profile={{ bio: "old" } as UserProfile} />);
  fireEvent.click(screen.getByText("Edit"));
  expect(screen.getByRole("textbox")).not.toHaveProperty("readOnly", true);
  fireEvent.click(screen.getByText("Save"));
  expect(screen.getByRole("textbox")).toHaveProperty("readOnly", true);
  await act(async () => finish({ bio: "old" }));
  expect(screen.queryByRole("textbox")).toBeNull();
});
