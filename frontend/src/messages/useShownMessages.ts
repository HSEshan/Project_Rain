import { useCallback, useMemo, useState } from "react";
import type { StoredMessage } from "../shared/messageStore";

/** As many as the server sends in one page. */
const PAGE = 50;

/** The oldest number to show so that `count` are shown; 0 for all there are. */
const startAt = (messages: StoredMessage[], count: number) =>
  count >= messages.length ? 0 : messages[messages.length - count].seq;

/**
 * The part of a conversation to draw: the newest page when it opens, and a page
 * more each time the reader nears the top.
 *
 * Everything read so far stays in the store, and drawing all of it again is
 * what made reopening a long conversation slow. The start is a message number,
 * not a count, so a message arriving does not push the oldest one off the top.
 */
export function useShownMessages(channelId: string, messages: StoredMessage[]) {
  const [start, setStart] = useState(() => ({
    channelId,
    seq: startAt(messages, PAGE),
  }));
  let { seq } = start;
  if (start.channelId !== channelId) {
    seq = startAt(messages, PAGE);
    setStart({ channelId, seq });
  }

  const first = messages.findIndex((message) => message.seq >= seq);
  // Below 0 when everything from the start on was deleted: show the rest
  const hidden = Math.max(first, 0);
  // Once all is shown it stays so. A start left behind would hide the next page
  // from the server.
  if (!hidden && seq && messages.length) setStart({ channelId, seq: 0 });

  const shown = useMemo(
    () => (hidden ? messages.slice(hidden) : messages),
    [messages, hidden]
  );
  /** Show a page more of what is held. False when all of it is shown. */
  const showOlder = useCallback((): boolean => {
    if (!hidden) return false;
    const count = messages.length - hidden + PAGE;
    setStart({ channelId, seq: startAt(messages, count) });
    return true;
  }, [channelId, messages, hidden]);

  return { shown, showOlder, allShown: !hidden };
}
