import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { useVoiceStore } from "./voiceStore";
import VolumeControl from "./VolumeControl";

it("returns focus to its button when Escape closes it", () => {
  useVoiceStore.setState({ audible: ["a"] });
  render(<VolumeControl />);
  const button = screen.getByRole("button", { name: "Sound settings" });
  fireEvent.click(button);
  screen.getByLabelText("Output volume").focus();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(document.activeElement).toBe(button);
});
