import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import App from "./App";

vi.mock("./landing_page/LandingPage", () => ({ default: () => <p>Landing</p> }));

it("sends an address that matches nothing to the landing page", async () => {
  window.history.replaceState(null, "", "/nothing/here");
  render(<App />);
  expect(await screen.findByText("Landing")).toBeTruthy();
  expect(window.location.pathname).toBe("/");
});
