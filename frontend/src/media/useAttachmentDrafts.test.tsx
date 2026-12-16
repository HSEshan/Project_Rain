import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useAttachmentDrafts } from "./useAttachmentDrafts";

vi.mock("./apiClient", () => ({
  MAX_ATTACHMENTS_PER_MESSAGE: 4,
  preflightError: () => null,
  uploadAttachment: () => new Promise(() => {}),
}));
afterEach(() => vi.unstubAllGlobals());

it("revokes every preview it made, in Strict Mode too", () => {
  const made: string[] = [];
  const revoked: string[] = [];
  vi.stubGlobal("URL", {
    createObjectURL: () => {
      made.push(`blob:${made.length}`);
      return made[made.length - 1];
    },
    revokeObjectURL: (url: string) => revoked.push(url),
  });
  const { result, unmount } = renderHook(() => useAttachmentDrafts("a"), {
    wrapper: StrictMode,
  });
  act(() => result.current.add([new File(["x"], "a.png"), new File(["y"], "b.png")]));
  expect(result.current.drafts).toHaveLength(2);
  unmount();
  expect(made).toHaveLength(2);
  expect([...revoked].sort()).toEqual(made);
});
