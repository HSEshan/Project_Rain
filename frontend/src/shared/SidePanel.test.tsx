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

it("takes focus when it opens and gives it back when it closes", () => {
  render(
    <MemoryRouter>
      <button>Open menu</button>
      <SidePanel label="Channels"><a href="/x">general</a></SidePanel>
    </MemoryRouter>
  );
  const panel = screen.getByLabelText("Channels");
  expect(panel.className).toMatch(/(^| )invisible( |$)/);
  const opener = screen.getByText("Open menu");
  opener.focus();
  act(() => useUiStore.getState().setPanelOpen(true));
  expect(panel.className).not.toMatch(/(^| )invisible( |$)/);
  expect(document.activeElement).toBe(panel);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(document.activeElement).toBe(opener);
});
