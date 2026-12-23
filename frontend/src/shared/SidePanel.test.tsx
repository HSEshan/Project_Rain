// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import Modal from "./Modal";
import SidePanel from "./SidePanel";
import { useUiStore } from "./uiStore";

it("Escape closes a dialog over the drawer first, then the drawer", () => {
  const onClose = vi.fn();
  const page = (isOpen: boolean) => (
    <MemoryRouter>
      <SidePanel label="Channels">x</SidePanel>
      <Modal isOpen={isOpen} onClose={onClose} title="Create">y</Modal>
    </MemoryRouter>
  );
  const { rerender } = render(page(false));
  act(() => useUiStore.getState().setPanelOpen(true));
  rerender(page(true));
  expect(screen.getByRole("dialog")).toBeTruthy();

  fireEvent.keyDown(document, { key: "Escape" });
  expect(onClose).toHaveBeenCalledOnce();
  expect(useUiStore.getState().panelOpen).toBe(true);

  rerender(page(false));
  fireEvent.keyDown(document, { key: "Escape" });
  expect(useUiStore.getState().panelOpen).toBe(false);
});
