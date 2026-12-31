import type { StoredMessage } from "../shared/messageStore";

/** Messages from the same person within this window share one header. */
const GROUP_WINDOW_MS = 5 * 60 * 1000;

function dayLabel(iso: string): string {
  const date = new Date(iso);
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);

  const sameDay = (a: Date, b: Date) => a.toDateString() === b.toDateString();
  if (sameDay(date, yesterday)) return "Yesterday";
  return date.toLocaleDateString(undefined, {
    month: "long",
    day: "numeric",
    year: date.getFullYear() === today.getFullYear() ? undefined : "numeric",
  });
}

export const timeLabel = (iso: string) =>
  new Date(iso).toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
  });

/**
 * The time without its AM/PM, for the gutter beside a grouped message. The
 * gutter is only as wide as an avatar, and "10:42 AM" is not; the full time is
 * one line up in the group's header and in the title.
 */
export const shortTimeLabel = (iso: string) =>
  new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" })
    .formatToParts(new Date(iso))
    .filter((part) => part.type !== "dayPeriod")
    .map((part) => part.value)
    .join("")
    .trim();

export type Row =
  | { kind: "day"; key: string; label: string }
  | { kind: "message"; key: string; message: StoredMessage; grouped: boolean };

/**
 * Flatten the message list into render rows: date separators, plus a flag for
 * whether each message continues the previous author's run. Doing this once
 * here keeps the row component free of neighbour lookups.
 */
export function buildRows(messages: StoredMessage[], today: string): Row[] {
  const rows: Row[] = [];
  let lastDay = "";
  let previous: StoredMessage | undefined;

  for (const message of messages) {
    const day = new Date(message.created_at).toDateString();
    if (day !== lastDay) {
      rows.push({
        kind: "day",
        key: "day-" + day,
        label: day === today ? "Today" : dayLabel(message.created_at),
      });
      lastDay = day;
      previous = undefined;
    }
    const grouped =
      !!previous &&
      previous.sender_id === message.sender_id &&
      new Date(message.created_at).getTime() -
        new Date(previous.created_at).getTime() <
        GROUP_WINDOW_MS;

    rows.push({ kind: "message", key: message.id, message, grouped });
    previous = message;
  }
  return rows;
}
