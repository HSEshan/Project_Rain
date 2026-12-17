import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useAttachmentDrafts } from "./useAttachmentDrafts";

vi.mock("./apiClient", () => ({
  MAX_ATTACHMENTS_PER_MESSAGE: 4,
  preflightError: (file: File) => file.size > 8 * 1024 * 1024 ? "Too large" : null,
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

it("does not count a refused file against the remaining slots", () => {
  vi.stubGlobal("URL", { createObjectURL: () => "blob:test", revokeObjectURL: vi.fn() });
  const { result, unmount } = renderHook(() => useAttachmentDrafts("a"));
  const image = new File(["x"], "a.png");
  const large = new File([new Uint8Array(8 * 1024 * 1024 + 1)], "large.png");
  act(() => result.current.add([image, image, image]));
  act(() => result.current.add([large, image]));
  expect(result.current.drafts).toHaveLength(4);
  expect(result.current.notice).toBe("Too large");
  unmount();
});
