import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import Logo from "./Logo";

it("paints each droplet with its own gradient", () => {
  const { container } = render(<><Logo /><Logo /></>);
  const ids = [...container.querySelectorAll("linearGradient")].map((g) => g.id);
  const fills = [...container.querySelectorAll("path")].map((p) => p.getAttribute("fill"));
  expect(new Set(ids).size).toBe(2);
  expect(fills).toEqual(ids.map((id) => `url(#${id})`));
});
