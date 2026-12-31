import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { FiImage, FiSend, FiX } from "react-icons/fi";
import type { Attachment } from "../shared/types";
import { useWebSocket } from "../realtime/WebsocketProvider";
import { useMessageStore, type StoredMessage } from "../shared/messageStore";
import { useReadStore } from "../shared/readStore";
import { useChannel } from "../shared/channelQueries";
import { useGuild, useGuildMembers } from "../guild/queries";
import { can } from "../guild/permissions";
import { GuildPermission } from "../guild/types";
import { eventBus } from "../realtime/EventBus";
import {
  EventAction,
  EventType,
  TargetType,
  type EventPayload,
} from "../realtime/eventType";
import { useAuth } from "../auth/AuthContext";
import { useUserStore } from "../shared/userStore";
import { Button } from "../shared/Button";
import Spinner from "../shared/Spinner";
import ViewHeader from "../shared/ViewHeader";
import EmojiPicker from "./EmojiPicker";
import { useShownMessages } from "./useShownMessages";
import { MAX_DRAFT_LENGTH, insertAtCaret } from "./draft";
import { MessageRow } from "./MessageRow";
import { buildRows } from "./messageRows";
import { useAttachmentDrafts } from "../media/useAttachmentDrafts";
import { sendUntilSeen } from "../shared/unseenMessages";
import {
  ACCEPTED_IMAGE_TYPES,
  MAX_ATTACHMENTS_PER_MESSAGE,
} from "../media/apiClient";

/** The rule in index.css stops CSS motion; a scroll asked for here is ours. */
const prefersReducedMotion = () =>
  window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

export interface MessageViewProps {
  channelId: string;
  /** Rendered as the header: DM participants, or the channel name in a guild. */
  title: string;
  icon?: React.ReactNode;
  subtitle?: string;
  actions?: React.ReactNode;
  /**
   * Slot directly above the composer. The DM views put the call bar here so it
   * sits with the controls rather than in the scrolling message list, where it
   * would drift out of view mid-call.
   */
  aboveComposer?: React.ReactNode;
}

/**
 * The shape of a conversation while its history is on the way. Known shape, so
 * not a spinner, and never the "no messages yet" copy, which would be a claim.
 */
function HistorySkeleton() {
  const rows = [
    [40, 72],
    [28, 55],
    [36, 80, 46],
  ];
  return (
    <div
      role="status"
      aria-label="Loading messages"
      className="flex h-full flex-col justify-end gap-5 px-4 pb-4 sm:px-6"
    >
      {rows.map((widths, i) => (
        <div key={i} className="flex gap-3 motion-safe:animate-pulse">
          <span className="h-8 w-8 shrink-0 rounded-full bg-raised" />
          <div className="flex-1 space-y-2 pt-1">
            {widths.map((w, j) => (
              <span
                key={j}
                className="block h-3 rounded-control bg-raised"
                style={{ width: `${w}%` }}
              />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

// The getter builds a fresh array. Read it once per store snapshot, and
// keep the previous array when only another channel changed.
function channelSelector(channelId: string) {
  type State = ReturnType<typeof useMessageStore.getState>;
  let previous: State | undefined;
  let messages: StoredMessage[] = [];
  return (state: State) => {
    if (state === previous) return messages;
    const next = state.getChannelMessages(channelId);
    if (next.length !== messages.length || next.some((m, i) => m !== messages[i])) {
      messages = next;
    }
    previous = state;
    return messages;
  };
}

/**
 * Chat surface for one channel. Channel-agnostic on purpose — DMs and guild
 * text channels are the same thing to the message store and the WS protocol.
 */
export function MessageView({
  channelId,
  title,
  icon,
  subtitle,
  actions,
  aboveComposer,
}: MessageViewProps) {
  const fetchChannelMessages = useMessageStore((state) => state.fetchChannelMessages);
  const fetchOlderMessages = useMessageStore((state) => state.fetchOlderMessages);
  const selectMessages = useMemo(() => channelSelector(channelId), [channelId]);
  const messages = useMessageStore(selectMessages);
  const { shown, showOlder, allShown } = useShownMessages(channelId, messages);
  const historyStatus = useMessageStore((state) => state.status[channelId]);
  // A string while there is more to load, null at the start of the channel
  const olderCursor = useMessageStore((state) => state.older[channelId]);
  const olderStatus = useMessageStore(
    (state) => state.olderStatus[channelId] ?? "idle"
  );
  const setActiveChannel = useReadStore((state) => state.setActiveChannel);
  const markRead = useReadStore((state) => state.markRead);
  const fetchUsers = useUserStore((state) => state.fetchUsers);
  const { getWs } = useWebSocket();
  const { getCurrentUser } = useAuth();

  const currentUser = getCurrentUser();

  // Moderation only exists in a guild. A DM has no guild, so `can` is false and
  // only your own messages get a delete button.
  const guildId = useChannel(channelId)?.guild_id ?? undefined;
  const guild = useGuild(guildId);
  const { data: guildMembers } = useGuildMembers(guildId);
  const canModerate = (authorId: string) => {
    if (!guildMembers || !can(guild, GuildPermission.MANAGE_MESSAGES)) return false;
    const author = guildMembers.find((m) => m.user_id === authorId);
    // Someone who has left is below everyone who moderates
    return !author || author.below_me;
  };
  const currentUserId = currentUser?.id;

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const focusComposer = useCallback(() => inputRef.current?.focus(), []);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState("");
  const [sendError, setSendError] = useState("");
  // What went out lately, by message id, so a refusal can put it back. The channel is
  // part of it because this view outlives a channel switch: a refusal for a
  // message sent elsewhere must not land in this composer, least of all its
  // images.
  const sentRef = useRef(
    new Map<string, { channelId: string; text: string; attachments: Attachment[] }>()
  );
  const attachments = useAttachmentDrafts(channelId);
  const restoreAttachments = attachments.restore;
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Refresh relative day labels on the first render after midnight.
  const today = new Date().toDateString();
  const rows = useMemo(() => buildRows(shown, today), [shown, today]);

  useEffect(() => {
    if (!channelId) return;
    if (inputRef.current) inputRef.current.style.height = "";
    setDraft("");
    setSendError("");
    fetchChannelMessages(channelId);
  }, [channelId, fetchChannelMessages]);

  // This channel is the one on screen: messages arriving here are read.
  useEffect(() => {
    setActiveChannel(channelId);
    return () => setActiveChannel(null);
  }, [channelId, setActiveChannel]);

  // Read up to the newest message shown, once history is in. Up to that
  // message, not "now", so one that lands mid-request stays unread.
  const newest = messages[messages.length - 1];
  useEffect(() => {
    if (historyStatus !== "ready") return;
    if (document.visibilityState !== "visible") return;
    markRead(channelId, newest?.seq);
  }, [channelId, historyStatus, newest?.seq, markRead]);

  // Guild channels can carry messages from members we have never loaded.
  // Only request authors when what is shown starts elsewhere or changes length.
  useEffect(() => {
    const senderIds = [...new Set(shown.map((m) => m.sender_id))];
    if (senderIds.length > 0) fetchUsers(senderIds);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channelId, shown[0]?.id, shown.length, fetchUsers]);

  // An older page is inserted above what the reader is looking at, which pushes
  // it down by the page's height. Before paint, move the scroll position by the
  // same amount so the words under their eyes stay put.
  const anchorRef = useRef<{
    channelId: string;
    oldestId?: string;
    newestSeq?: number;
    scrollHeight: number;
  }>({ channelId, scrollHeight: 0 });
  // Whether the newest message is in view, as of the last scroll. A new one, or
  // the list getting shorter (a longer draft, a call starting), then keeps to
  // the bottom; someone reading further up is left where they are.
  const atBottomRef = useRef(true);
  const [newMessages, setNewMessages] = useState(false);
  const lastTopRef = useRef(0);
  useLayoutEffect(() => {
    const node = scrollRef.current;
    if (!node) return;
    const previous = anchorRef.current;
    const oldestId = shown[0]?.id;
    const lastSeq = previous.channelId === channelId ? previous.newestSeq : undefined;
    if (previous.channelId !== channelId || !newest) setNewMessages(false);
    // Deleting the last message moves the sequence backwards. Leave the reader in place.
    if (
      newest &&
      (lastSeq === undefined ||
        (newest.seq > lastSeq && (atBottomRef.current || newest.sender_id === currentUserId)))
    ) {
      atBottomRef.current = true;
      node.scrollTo({ top: node.scrollHeight, behavior: lastSeq === undefined || prefersReducedMotion() ? undefined : "smooth" });
    } else if (newest && lastSeq !== undefined && newest.seq > lastSeq) {
      setNewMessages(true);
    } else if (
      previous.channelId === channelId &&
      previous.oldestId !== undefined &&
      oldestId !== previous.oldestId &&
      newest?.seq === previous.newestSeq
    ) {
      node.scrollTop += node.scrollHeight - previous.scrollHeight;
    }
    anchorRef.current = {
      channelId,
      oldestId,
      newestSeq: newest?.seq,
      scrollHeight: node.scrollHeight,
    };
  }, [shown, channelId, newest, currentUserId]);

  // What is held first, then the server. A failed request waits for the retry
  // at the top.
  const loadOlder = useCallback(() => {
    if (showOlder() || olderStatus !== "idle") return;
    void fetchOlderMessages(channelId);
  }, [showOlder, olderStatus, fetchOlderMessages, channelId]);

  // Near the top, bring in the page before. Images loading after the last render
  // change the height too, so the anchor's height is refreshed on every scroll.
  const LOAD_OLDER_WITHIN_PX = 400;
  const AT_BOTTOM_WITHIN_PX = 80;
  const handleScroll = () => {
    const node = scrollRef.current;
    if (!node) return;
    anchorRef.current.scrollHeight = node.scrollHeight;
    // Only an upward scroll leaves the bottom: our own smooth scroll passes
    // through every position on its way down.
    if (node.scrollHeight - node.clientHeight - node.scrollTop < AT_BOTTOM_WITHIN_PX) {
      atBottomRef.current = true;
      setNewMessages(false);
    } else if (node.scrollTop < lastTopRef.current) {
      atBottomRef.current = false;
    }
    lastTopRef.current = node.scrollTop;
    if (node.scrollTop < LOAD_OLDER_WITHIN_PX) loadOlder();
  };

  useEffect(() => {
    const node = scrollRef.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (atBottomRef.current) node.scrollTop = node.scrollHeight;
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // A first page shorter than the screen never scrolls, so the handler above
  // would never fire. Keep loading until the list overflows or the channel
  // starts.
  useEffect(() => {
    const node = scrollRef.current;
    if (!node || historyStatus !== "ready") return;
    if (node.scrollHeight <= node.clientHeight + LOAD_OLDER_WITHIN_PX) loadOlder();
  }, [historyStatus, olderCursor, shown.length, loadOlder]);

  // Grow the composer with its content, up to a cap, then scroll internally.
  const resizeInput = () => {
    const node = inputRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = Math.min(node.scrollHeight, 160) + "px";
  };

  const canSend =
    (!!draft.trim() || attachments.readyIds.length > 0) && !attachments.uploading;

  // Sending clears the composer before the server has answered, so a refusal has
  // to put the words back or they are simply gone.
  useEffect(() => {
    const onNotification = (event: EventPayload) => {
      if (event.metadata?.action !== EventAction.RATE_LIMITED) return;
      const id = String(event.metadata.message_id);
      const refused = sentRef.current.get(id);
      // A refusal for a message sent from another channel is not about this
      // composer, and an error here would point at the wrong conversation.
      if (!refused || refused.channelId !== channelId) return;
      setSendError(event.text);
      sentRef.current.delete(id);
      setDraft((current) => current || refused.text);
      restoreAttachments(refused.attachments);
      requestAnimationFrame(resizeInput);
    };
    eventBus.on(EventType.NOTIFICATION, onNotification);
    return () => eventBus.off(EventType.NOTIFICATION, onNotification);
  }, [channelId, restoreAttachments]);

  const sendMessage = () => {
    const text = draft.trim();
    if (!canSend) return;
    const ws = getWs();
    if (ws?.readyState !== WebSocket.OPEN) {
      setSendError("Not connected. Reconnecting, your message was not sent.");
      return;
    }
    const id = crypto.randomUUID();
    sendUntilSeen(
      ws,
      id,
      JSON.stringify({
        id,
        event_type: EventType.MESSAGE,
        // The gateway only accepts messages to a channel and rebuilds the frame
        // from `target_id`.
        target_type: TargetType.CHANNEL,
        target_id: channelId,
        text,
        // Only a request: the gateway links each id that is ours and unsent,
        // and tells every recipient (us included) what it actually attached.
        ...(attachments.readyIds.length > 0 && {
          metadata: { attachment_ids: attachments.readyIds },
        }),
      })
    );
    const sent = sentRef.current;
    sent.set(id, { channelId, text, attachments: attachments.ready });
    // More than a refusal can still be on its way for
    if (sent.size > 20) sent.delete(sent.keys().next().value!);
    setDraft("");
    setSendError("");
    attachments.clear();
    requestAnimationFrame(resizeInput);
  };

  // At the caret, not the end: someone fixing a sentence midway wants the emoji
  // where they were typing.
  const insertEmoji = (emoji: string) => {
    const result = insertAtCaret(inputRef.current, draft, emoji);
    if (!result) return;
    setDraft(result.next);
    requestAnimationFrame(() => {
      result.place();
      resizeInput();
    });
  };

  // A pasted screenshot is the most common way an image enters a chat, so the
  // textarea accepts one directly. Text pastes are left to the browser.
  const handlePaste = (e: React.ClipboardEvent) => {
    const images = Array.from(e.clipboardData.files).filter((file) =>
      file.type.startsWith("image/")
    );
    if (images.length === 0) return;
    e.preventDefault();
    attachments.add(images);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };

  return (
    <div className="flex min-w-0 flex-1 flex-col bg-canvas">
      <ViewHeader
        icon={icon}
        title={title}
        subtitle={subtitle}
        actions={actions}
      />

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        // `overflow-anchor: none`: the layout effect above holds the reading
        // position when an older page lands. Chrome's own scroll anchoring does
        // the same whenever the list is not at the very top, and the two
        // together moved it twice. Safari has none, so ours is the one kept.
        className="flex-1 overflow-y-auto overscroll-contain py-2 [overflow-anchor:none]"
      >
        {messages.length > 0 && allShown && olderStatus === "loading" && (
          // No height of its own, or it would push the messages down and back
          <div className="sticky top-0 z-10 flex h-0 justify-center">
            <Spinner className="mt-3 h-4 w-4 shrink-0" />
          </div>
        )}
        {messages.length > 0 && allShown && olderStatus === "error" && (
          <div
            role="alert"
            className="flex items-center justify-center gap-3 px-4 py-3 text-sm text-fog"
          >
            <span>Couldn't load older messages.</span>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void fetchOlderMessages(channelId)}
            >
              Try again
            </Button>
          </div>
        )}
        {messages.length > 0 && allShown && olderCursor === null && (
          <div className="px-4 pb-2 pt-6 sm:px-6">
            <p className="max-w-full break-words text-base font-medium text-mist">
              This is the beginning of {title}
            </p>
          </div>
        )}
        {messages.length === 0 && historyStatus === "error" ? (
          <div
            role="alert"
            className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center"
          >
            <p className="text-base font-medium text-mist">
              Couldn't load this conversation
            </p>
            <p className="max-w-sm text-sm text-fog">
              The server didn't answer. Your messages are still there.
            </p>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void fetchChannelMessages(channelId)}
            >
              Try again
            </Button>
          </div>
        ) : messages.length === 0 && historyStatus !== "ready" ? (
          <HistorySkeleton />
        ) : messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-2 px-6 text-center">
            <p className="max-w-full break-words text-base font-medium text-mist">
              This is the beginning of {title}
            </p>
            <p className="max-w-sm text-sm text-fog">
              No messages yet. Say something to get it started.
            </p>
          </div>
        ) : (
          rows.map((row) =>
            row.kind === "day" ? (
              <div
                key={row.key}
                className="flex items-center gap-3 px-4 py-4 sm:px-6"
              >
                <span className="h-px flex-1 bg-line" />
                <span className="rounded-full border border-line px-2.5 py-0.5 text-[11px] font-medium text-muted">
                  {row.label}
                </span>
                <span className="h-px flex-1 bg-line" />
              </div>
            ) : (
              <MessageRow
                key={row.key}
                message={row.message}
                grouped={row.grouped}
                isMine={row.message.sender_id === currentUserId}
                canDelete={
                  row.message.sender_id === currentUserId ||
                  canModerate(row.message.sender_id)
                }
                selfName={currentUser?.username}
                onEdited={focusComposer}
              />
            )
          )
        )}
      </div>

      {newMessages && (
        <div className="relative flex justify-center">
          <button
            type="button"
            className="absolute bottom-2 z-10 rounded-full bg-white px-3 py-1 text-sm font-medium text-canvas shadow-lift focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white"
            onClick={() => {
              const node = scrollRef.current;
              if (!node) return;
              node.scrollTo({
                top: node.scrollHeight,
                behavior: prefersReducedMotion() ? "instant" : "smooth",
              });
            }}
          >
            New messages
          </button>
        </div>
      )}
      {aboveComposer}

      <div className="shrink-0 px-3 pb-4 pt-2 sm:px-6">
        {sendError && <p className="mb-2 text-xs text-danger">{sendError}</p>}
        {attachments.notice && (
          <p className="mb-2 text-xs text-danger">{attachments.notice}</p>
        )}
        {/* `relative`: the emoji popover anchors to this box, not its button */}
        <div className="relative rounded-card border border-line bg-surface p-2 transition-colors focus-within:border-fog">
          {attachments.drafts.length > 0 && (
            <ul className="flex flex-wrap gap-2 px-1 pb-2 pt-1">
              {attachments.drafts.map((item) => (
                <li key={item.localId} className="relative">
                  <img
                    src={item.previewUrl}
                    alt=""
                    className={`h-16 w-16 rounded-control border object-cover ${
                      item.error ? "border-danger/60 opacity-50" : "border-line"
                    }`}
                  />
                  {!item.attachment && !item.error && (
                    // Upload progress as a bar along the bottom of the thumbnail
                    <span className="absolute inset-x-1 bottom-1 h-1 overflow-hidden rounded-full bg-canvas/70">
                      <span
                        className="block h-full bg-white transition-[width]"
                        style={{ width: `${Math.round(item.progress * 100)}%` }}
                      />
                    </span>
                  )}
                  {item.error && (
                    <span
                      title={item.error}
                      className="absolute inset-0 flex items-center justify-center rounded-control text-center text-[10px] font-medium leading-tight text-danger"
                    >
                      Failed
                    </span>
                  )}
                  <button
                    onClick={() => attachments.remove(item.localId)}
                    aria-label="Remove image"
                    className="absolute -right-1.5 -top-1.5 flex h-5 w-5 items-center justify-center rounded-full border border-line bg-raised text-mist hover:bg-line hover:text-danger"
                  >
                    <FiX size={11} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="flex items-end gap-2">
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={attachments.drafts.length >= MAX_ATTACHMENTS_PER_MESSAGE}
              aria-label="Attach images"
              title="Attach images"
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-control text-fog transition-colors hover:bg-raised hover:text-white disabled:opacity-40"
            >
              <FiImage size={17} />
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept={ACCEPTED_IMAGE_TYPES}
              multiple
              className="hidden"
              onChange={(e) => {
                attachments.add(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
            <EmojiPicker onPick={insertEmoji} />
            <textarea
              ref={inputRef}
              rows={1}
              maxLength={MAX_DRAFT_LENGTH}
              value={draft}
              onChange={(e) => {
                setDraft(e.target.value);
                resizeInput();
              }}
              onKeyDown={handleKeyDown}
              onPaste={handlePaste}
              placeholder={`Message ${title}`}
              aria-label={`Message ${title}`}
              className="max-h-40 min-w-0 flex-1 resize-none bg-transparent px-1 py-2 text-[15px] text-white placeholder-muted placeholder:truncate focus:outline-none focus-visible:ring-0 focus-visible:ring-offset-0"
            />
            <button
              onClick={sendMessage}
              disabled={!canSend}
              aria-label="Send message"
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-control bg-accent text-canvas transition-[background-color,color] hover:bg-accent-hover disabled:bg-line disabled:text-muted"
            >
              <FiSend size={15} />
            </button>
          </div>
        </div>
        <p className="mt-1.5 hidden px-1 text-[11px] text-muted sm:block">
          <kbd className="font-sans">Enter</kbd> to send ·{" "}
          <kbd className="font-sans">Shift + Enter</kbd> for a new line
        </p>
      </div>
    </div>
  );
}
