import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { Queries } from "../test/queries";
import TourOverlay from "./TourOverlay";
import { useTourStore } from "./tourStore";

vi.mock("../guild/apiClient", () => ({ getUserGuilds: async () => [] }));

const tour = useTourStore.getState;

beforeEach(() => tour().start());

it("passes over skipped targets in both directions", () => {
  tour().skipStep("messages");
  tour().next();
  expect(tour().currentStep()?.id).toBe("guilds");
  tour().back();
  expect(tour().currentStep()?.id).toBe("home");
});

function showTour() {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockReturnValue(new DOMRect(20, 20, 40, 40));
  render(
    <MemoryRouter initialEntries={["/home"]}>
      <div data-tour="nav-home" />
      <div data-tour="nav-messages" />
      <TourOverlay />
    </MemoryRouter>,
    { wrapper: Queries }
  );
}

it("leaves Enter on Skip tour to the native button action", () => {
  showTour();
  const skip = screen.getByText("Skip tour");
  skip.focus();
  fireEvent.keyDown(skip, { key: "Enter" });
  expect(tour().index).toBe(0);
});

it("keeps tour controls scrollable on short screens", () => {
  showTour();
  const card = screen.getByLabelText("End tour").parentElement!;
  expect(card.style.maxHeight).toContain("dvh");
  expect(card.style.overflowY).toBe("auto");
});

it("keeps Tab and Shift+Tab within the active tour", () => {
  showTour();
  const first = screen.getByLabelText("End tour");
  const last = screen.getByRole("button", { name: "Next" });
  last.focus();
  fireEvent.keyDown(last, { key: "Tab" });
  expect(document.activeElement).toBe(first);
  fireEvent.keyDown(first, { key: "Tab", shiftKey: true });
  expect(document.activeElement).toBe(last);
});
