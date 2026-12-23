import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { expect, it, vi } from "vitest";
import LoginForm from "./LoginForm";

vi.mock("./AuthContext", () => ({ useAuth: () => ({ login: vi.fn() }) }));
vi.mock("./apiClient", () => ({
  postLogin: async () => ({ status: 200, data: { access_token: "t" } }),
}));

function Home() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Back</button>;
}

it("does not leave the sign-in form behind the Back button", async () => {
  render(
    <MemoryRouter initialEntries={["/", "/login"]}>
      <Routes>
        <Route path="/" element={<p>Landing</p>} />
        <Route path="/login" element={<LoginForm />} />
        <Route path="/home" element={<Home />} />
      </Routes>
    </MemoryRouter>
  );
  await act(async () => { fireEvent.click(screen.getByText("Sign in")); });
  fireEvent.click(screen.getByText("Back"));
  expect(screen.getByText("Landing")).toBeTruthy();
});
