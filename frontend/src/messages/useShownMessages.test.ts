import { act, renderHook } from "@testing-library/react";
import { expect, it } from "vitest";
import type { Message } from "../shared/types";
import { useShownMessages } from "./useShownMessages";

/** Messages numbered `from` to `to`. */
const history = (from: number, to: number) =>
  Array.from({ length: to - from + 1 }, (_, i) => ({
    id: `m${from + i}`,
    seq: from + i,
  })) as Message[];

const open = (messages: Message[], channelId = "a") =>
  renderHook(({ id, held }) => useShownMessages(id, held), {
    initialProps: { id: channelId, held: messages },
  });
type Opened = ReturnType<typeof open>["result"];
const range = ({ current: { shown } }: Opened) => [shown[0]?.seq, shown.at(-1)?.seq];

it("opens a long conversation at its newest page, then shows a page more each time", () => {
  const { result } = open(history(1, 120));
  expect(range(result)).toEqual([71, 120]);
  expect(result.current.allShown).toBe(false);
  act(() => void result.current.showOlder());
  expect(range(result)).toEqual([21, 120]);
  act(() => void result.current.showOlder());
  expect(range(result)).toEqual([1, 120]);
  expect(result.current.allShown).toBe(true);
  // Nothing more is held: time to ask the server
  expect(result.current.showOlder()).toBe(false);
});

it("shows a page fetched once everything held is on screen", () => {
  const { result, rerender } = open(history(51, 100));
  rerender({ id: "a", held: history(1, 100) });
  expect(range(result)).toEqual([1, 100]);
});

it("shows the first page of a channel that opened empty", () => {
  const { result, rerender } = open([]);
  expect(result.current.allShown).toBe(true);
  rerender({ id: "a", held: history(1, 50) });
  expect(range(result)).toEqual([1, 50]);
});

it("keeps the oldest one shown when a message arrives or the newest go", () => {
  const { result, rerender } = open(history(1, 120));
  rerender({ id: "a", held: history(1, 125) });
  expect(range(result)).toEqual([71, 125]);
  rerender({ id: "a", held: history(1, 100) });
  expect(range(result)).toEqual([71, 100]);
});

it("starts over at the newest page on a channel change, and on coming back", () => {
  const { result, rerender } = open(history(1, 120));
  act(() => void result.current.showOlder());
  rerender({ id: "b", held: history(1, 200) });
  expect(range(result)).toEqual([151, 200]);
  rerender({ id: "a", held: history(1, 120) });
  expect(range(result)).toEqual([71, 120]);
});

it("is never empty while something is held", () => {
  const { result, rerender } = open(history(1, 120));
  rerender({ id: "a", held: history(1, 40) });
  expect(range(result)).toEqual([1, 40]);
});

it("shows an older page after a reload left only what was on screen", () => {
  const { result, rerender } = open(history(1, 120));
  rerender({ id: "a", held: history(71, 120) });
  rerender({ id: "a", held: history(21, 120) });
  expect(range(result)).toEqual([21, 120]);
});

it("keeps showing the older ones when all that was on screen is deleted", () => {
  const { result, rerender } = open(history(1, 120));
  rerender({ id: "a", held: history(1, 70) });
  rerender({ id: "a", held: [...history(1, 70), ...history(121, 121)] });
  expect(range(result)).toEqual([1, 121]);
});
