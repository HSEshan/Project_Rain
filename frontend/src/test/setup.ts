import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Testing Library only cleans up by itself when Vitest globals are on, and
// they are not: unmount whatever a test rendered so providers cannot leak
// sockets or timers into the next one.
afterEach(() => {
  cleanup();
});
