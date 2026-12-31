import { memo, useRef, useState } from "react";
import { FiEdit2, FiTrash2 } from "react-icons/fi";
import AttachmentGallery from "../media/AttachmentGallery";
import ProfileTrigger from "../profile/ProfileTrigger";
import Avatar from "../shared/Avatar";
import { errorText } from "../shared/errors";
import { deleteMessage, patchMessage } from "../shared/messageApiClient";
import { useMessageStore, type StoredMessage } from "../shared/messageStore";
import { useUserStore } from "../shared/userStore";
import { MAX_DRAFT_LENGTH, insertAtCaret } from "./draft";
import EmojiPicker from "./EmojiPicker";
import { isJumboEmoji } from "./emoji";
import { shortTimeLabel, timeLabel } from "./messageRows";

/** Edit in place. Enter saves and Escape cancels, as in the composer. */
function MessageEditor({
  message,
  onDone,
}: {
  message: StoredMessage;
  onDone: () => void;
}) {
  const updateMessage = useMessageStore((state) => state.updateMessage);
  const [text, setText] = useState(message.content);
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    if (text === message.content) return onDone();
    setBusy(true);
    setError("");
    try {
      const saved = await patchMessage(message.id, text);
      // Yours is the one client that must not wait for the event to catch up
      updateMessage(message.id, {
        content: saved.content,
        edited_at: saved.edited_at,
        change_seq: saved.change_seq,
      });
      onDone();
    } catch (err) {
      setError(errorText(err, "Could not save that edit."));
      setBusy(false);
    }
  };

  return (
    // `relative` so the picker's popover anchors to the editor
    <div className="relative mt-0.5">
      <textarea
        ref={editorRef}
        autoFocus
        aria-label="Edit message"
        value={text}
        rows={Math.min(text.split("\n").length, 8)}
        maxLength={MAX_DRAFT_LENGTH}
        disabled={busy}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === "Escape" && !e.defaultPrevented) onDone();
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            void save();
          }
        }}
        className="w-full resize-none rounded-control border border-line bg-surface px-3 py-2 text-[15px] text-white focus:border-mist focus:outline-none focus:ring-1 focus:ring-mist"
      />
      <div className="flex items-center gap-2">
        <EmojiPicker
          disabled={busy}
          onPick={(emoji) => {
            const result = insertAtCaret(editorRef.current, text, emoji);
            if (!result) return;
            setText(result.next);
            requestAnimationFrame(result.place);
          }}
        />
        {error ? (
          <p role="alert" className="text-xs text-danger">{error}</p>
        ) : (
          <p className="text-[11px] text-muted">
            Enter to save, Escape to cancel
          </p>
        )}
      </div>
    </div>
  );
}

export const MessageRow = memo(function MessageRow({
  message,
  grouped,
  isMine,
  canDelete,
  selfName,
  onEdited,
}: {
  message: StoredMessage;
  grouped: boolean;
  isMine: boolean;
  canDelete: boolean;
  selfName?: string;
  /** The editor closed, and the focus it held needs somewhere to go. */
  onEdited: () => void;
}) {
  const removeMessage = useMessageStore((state) => state.removeMessage);
  const [editing, setEditing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");

  const remove = async () => {
    setDeleting(true);
    setError("");
    try {
      await deleteMessage(message.id);
      removeMessage(message.id);
    } catch (err) {
      setError(errorText(err, "Could not delete that message."));
      setConfirming(false);
      setDeleting(false);
    }
  };

  const author = useUserStore((state) => state.users[message.sender_id]);
  // The label says "You", but the avatar still needs a real name to derive an
  // initial from — the user store does not necessarily hold the current user.
  const authorName = isMine ? selfName : author?.username;
  const label = isMine ? "You" : authorName ?? "…";

  return (
    <div
      className={`group relative flex gap-3 px-4 transition-colors hover:bg-surface sm:px-6 ${
        grouped ? "py-0.5" : "pb-0.5 pt-4"
      }`}
    >
      {(isMine || canDelete) && !editing && (
        // A tap on a phone sets :hover, so this needs nothing of its own there.
        // No pointer events until then, or an invisible delete button would sit
        // over the end of the first line of text.
        <div className="pointer-events-none absolute right-4 top-0 z-10 flex items-center gap-0.5 rounded-control border border-line bg-surface p-0.5 opacity-0 transition-opacity focus-within:pointer-events-auto focus-within:opacity-100 group-hover:pointer-events-auto group-hover:opacity-100 sm:right-6">
          {confirming ? (
            <>
              <button
                onClick={() => void remove()}
                disabled={deleting}
                className="rounded-control px-2 py-0.5 text-xs font-medium text-danger hover:bg-danger/15 disabled:opacity-50"
              >
                Delete
              </button>
              <button
                onClick={() => setConfirming(false)}
                className="rounded-control px-2 py-0.5 text-xs text-fog hover:bg-raised"
              >
                Keep
              </button>
            </>
          ) : (
            <>
              {isMine && (
                <button
                  onClick={() => setEditing(true)}
                  aria-label="Edit message"
                  className="rounded-control p-1.5 text-muted hover:bg-raised hover:text-white"
                >
                  <FiEdit2 size={13} />
                </button>
              )}
              <button
                onClick={() => setConfirming(true)}
                aria-label="Delete message"
                className="rounded-control p-1.5 text-muted hover:bg-raised hover:text-danger"
              >
                <FiTrash2 size={13} />
              </button>
            </>
          )}
        </div>
      )}
      {grouped ? (
        // Keeps the text aligned and shows the timestamp only on hover, which
        // is what stops a long run of messages becoming a wall of metadata.
        <span
          title={timeLabel(message.created_at)}
          className="w-8 shrink-0 whitespace-nowrap pt-0.5 text-right text-[10px] tabular-nums leading-6 text-muted opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100"
        >
          {shortTimeLabel(message.created_at)}
        </span>
      ) : (
        <ProfileTrigger
          userId={message.sender_id}
          label={authorName ? `View ${authorName}` : "View profile"}
          className="mt-0.5 self-start"
        >
          <Avatar name={authorName} seed={message.sender_id} size="sm" />
        </ProfileTrigger>
      )}

      <div className="min-w-0 flex-1">
        {!grouped && (
          <p className="mb-0.5 flex min-w-0 items-baseline gap-2">
            {/* The name gives way to the time, never the other way round: a
                shrinking time breaks at its space and drops "AM" a line. */}
            <ProfileTrigger userId={message.sender_id} className="min-w-0">
              <span className="block truncate text-sm font-semibold text-white">
                {label}
              </span>
            </ProfileTrigger>
            <span className="shrink-0 whitespace-nowrap text-xs text-muted">
              {timeLabel(message.created_at)}
            </span>
          </p>
        )}
        {/* A message can be images alone, and an empty paragraph would still
            take a line of height above them. */}
        {editing ? (
          <MessageEditor
            message={message}
            onDone={() => {
              setEditing(false);
              onEdited();
            }}
          />
        ) : (
          message.content && (
            <p
              className={`whitespace-pre-wrap break-words text-mist ${
                isJumboEmoji(message.content)
                  ? "py-0.5 text-4xl leading-tight"
                  : "text-[15px] leading-relaxed"
              }`}
            >
              {message.content}
              {message.edited_at && (
                <span
                  title={new Date(message.edited_at).toLocaleString()}
                  className="ml-1.5 whitespace-nowrap text-[10px] text-muted"
                >
                  (edited)
                </span>
              )}
            </p>
          )
        )}
        {error && <p role="alert" className="text-xs text-danger">{error}</p>}
        <AttachmentGallery attachments={message.attachments ?? []} />
      </div>
    </div>
  );
});
