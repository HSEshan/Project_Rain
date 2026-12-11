import { describe, expect, it } from "vitest";
import { MAX_BULK_IDS, chunked } from "./bulk";

describe("chunked", () => {
  it("splits at the server's cap and keeps every id in order", () => {
    const ids = Array.from({ length: MAX_BULK_IDS * 2 + 1 }, (_, n) => `id-${n}`);
    const slices = chunked(ids);
    expect(slices.map((s) => s.length)).toEqual([MAX_BULK_IDS, MAX_BULK_IDS, 1]);
    expect(slices.flat()).toEqual(ids);
  });

  it("sends nothing for nothing", () => {
    expect(chunked([])).toEqual([]);
  });
});
