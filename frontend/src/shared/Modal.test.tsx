import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import Modal from "./Modal";

function Page({ autoFocus = false }: { autoFocus?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Open</button>
      <Modal isOpen={open} onClose={() => setOpen(false)} title="Settings">
        <input aria-label="Name" autoFocus={autoFocus} />
        <button>Save</button>
      </Modal>
    </>
  );
}

const openFrom = () => {
  const opener = screen.getByText("Open");
  opener.focus();
  fireEvent.click(opener);
  return opener;
};
const tab = (shiftKey = false) =>
  fireEvent.keyDown(document.activeElement!, { key: "Tab", shiftKey });

it("moves focus in, keeps Tab inside, and gives focus back", () => {
  render(<Page />);
  const opener = openFrom();
  expect(document.activeElement).toBe(screen.getByRole("dialog"));

  tab();
  expect(document.activeElement).toBe(screen.getByLabelText("Close"));
  tab(true);
  expect(document.activeElement).toBe(screen.getByText("Save"));
  tab();
  expect(document.activeElement).toBe(screen.getByLabelText("Close"));

  fireEvent.keyDown(document, { key: "Escape" });
  expect(document.activeElement).toBe(opener);
});

it("leaves an autofocused field focused and still remembers the opener", () => {
  render(<Page autoFocus />);
  const opener = openFrom();
  expect(document.activeElement).toBe(screen.getByLabelText("Name"));
  fireEvent.click(screen.getByLabelText("Close"));
  expect(document.activeElement).toBe(opener);
});

it("only the dialog on top answers Escape", () => {
  const under = vi.fn();
  const over = vi.fn();
  render(
    <>
      <Modal isOpen onClose={under} title="Under">x</Modal>
      <Modal isOpen onClose={over} title="Over">y</Modal>
    </>
  );
  fireEvent.keyDown(document, { key: "Escape" });
  expect(over).toHaveBeenCalledOnce();
  expect(under).not.toHaveBeenCalled();
});

it("keeps scroll locked and remembers the page opener when the lower dialog closes first", () => {
  const under = vi.fn();
  const over = vi.fn();
  const page = (first: boolean, second: boolean) => (
    <>
      <button>Launch</button>
      <Modal isOpen={first} onClose={under} title="Under"><button>Next</button></Modal>
      <Modal isOpen={second} onClose={over} title="Over">Details</Modal>
    </>
  );
  const { rerender } = render(page(false, false));
  const launch = screen.getByText("Launch");
  launch.focus();
  rerender(page(true, false));
  screen.getByText("Next").focus();
  rerender(page(true, true));
  rerender(page(false, true));
  expect.soft(document.body.style.overflow).toBe("hidden");
  expect(document.activeElement).toBe(screen.getByRole("dialog"));
  rerender(page(false, false));
  expect.soft(document.body.style.overflow).toBe("");
  document.body.style.overflow = "";
  expect(document.activeElement).toBe(launch);
});

it("returns focus inside the remaining dialog when both opened together", () => {
  const page = (first: boolean, second: boolean) => (
    <>
      <button>Launch</button>
      <Modal isOpen={first} onClose={vi.fn()} title="Under">First</Modal>
      <Modal isOpen={second} onClose={vi.fn()} title="Over">Second</Modal>
    </>
  );
  const { rerender } = render(page(false, false));
  screen.getByText("Launch").focus();
  rerender(page(true, true));
  rerender(page(true, false));
  expect(document.activeElement).toBe(screen.getByRole("dialog"));
});
