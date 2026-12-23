import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Input } from "./Input";

it("ties an error to its field for a screen reader", () => {
  const { rerender } = render(<Input label="Email" />);
  const field = screen.getByLabelText("Email");
  expect(field.getAttribute("aria-invalid")).toBeNull();
  rerender(<Input label="Email" error="Enter a valid email address." />);
  expect(field.getAttribute("aria-invalid")).toBe("true");
  const note = document.getElementById(field.getAttribute("aria-describedby")!);
  expect(note).toBe(screen.getByRole("alert"));
});
