import { expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import AddFriendModal from "./AddFriendModal";
import { useUiStore } from "../shared/uiStore";

const request = vi.fn();
vi.mock("./apiClient", () => ({ createFriendRequest: () => request() }));

it("does not clear a new username when an earlier request completes", async () => {
  let finish!: () => void;
  request.mockReturnValue(new Promise<void>((resolve) => { finish = resolve; }));
  const open = () => useUiStore.getState().setAddFriendOpen(true);
  open();
  const view = render(<AddFriendModal />);
  const input = () => screen.getByLabelText("Username") as HTMLInputElement;
  fireEvent.change(input(), { target: { value: "first" } });
  fireEvent.submit(input().form!);
  fireEvent.click(screen.getByLabelText("Close"));
  act(open);
  fireEvent.change(input(), { target: { value: "second" } });
  await act(async () => finish());
  expect(input().value).toBe("second");
  expect(screen.queryByText(/Request sent/)).toBeNull();
  view.unmount();
});
