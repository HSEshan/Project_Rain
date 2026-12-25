import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import { queryClient } from "../shared/queryClient";

// A failed read is retried after a second in the app; a test would wait for it
queryClient.setDefaultOptions({
  queries: { ...queryClient.getDefaultOptions().queries, retry: false },
});

// Testing Library only cleans up by itself when Vitest globals are on, and
// they are not: unmount whatever a test rendered so providers cannot leak
// sockets or timers into the next one.
afterEach(() => {
  cleanup();
  queryClient.clear();
});
