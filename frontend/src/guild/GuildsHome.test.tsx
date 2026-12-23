import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import GuildsHome from "./GuildsHome";

vi.mock("../utils/WebsocketProvider", () => ({ useWebSocket: () => ({ isConnected: true }) }));

it("names the create button, whose text is hidden on a phone", () => {
  render(<MemoryRouter><GuildsHome /></MemoryRouter>);
  expect(screen.getByLabelText("Create guild")).toBeTruthy();
});
