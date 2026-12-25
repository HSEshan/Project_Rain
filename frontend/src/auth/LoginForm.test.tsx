import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { queryClient } from "../shared/queryClient";
import { useUserStore } from "../shared/userStore";
import LoginForm from "./LoginForm";

vi.mock("./AuthContext", () => ({ useAuth: () => ({ login: vi.fn() }) }));
vi.mock("./apiClient", () => ({
  postLogin: async () => ({ status: 200, data: {} }),
}));

function Home() {
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>Back</button>;
}

const renderLogin = () =>
  render(
    <MemoryRouter initialEntries={["/", "/login"]}>
      <Routes>
        <Route path="/" element={<p>Landing</p>} />
        <Route path="/login" element={<LoginForm />} />
        <Route path="/home" element={<Home />} />
      </Routes>
    </MemoryRouter>
  );

it("does not leave the sign-in form behind the Back button", async () => {
  renderLogin();
  fireEvent.click(screen.getByText("Sign in"));
  fireEvent.click(await screen.findByText("Back"));
  expect(screen.getByText("Landing")).toBeTruthy();
});

it("drops the previous account's data when no sign-out came first", async () => {
  queryClient.setQueryData(["friends", "list"], [{ id: "1", username: "Sam" }]);
  useUserStore.getState().mergeUsers([{ id: "1", username: "Sam" }]);
  renderLogin();
  fireEvent.click(screen.getByText("Sign in"));
  await screen.findByText("Back");
  expect(queryClient.getQueryData(["friends", "list"])).toBeUndefined();
  expect(useUserStore.getState().users).toEqual({});
});
