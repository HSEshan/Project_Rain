import React, { useEffect, useRef } from "react";
import { FiX } from "react-icons/fi";

interface ModalProps {
  isOpen: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  children: React.ReactNode;
  className?: string;
}

const dialogs: { node: HTMLElement; opener: Element | null }[] = [];
let previousOverflow = "";

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="file"]), select:not([disabled]), textarea:not([disabled])';

/**
 * Escape closes, the backdrop closes, and the page behind stops scrolling —
 * the three things the old modal did not do. Focus moves in, stays in while it
 * is open, and goes back to whatever opened it.
 */
export default function Modal({
  isOpen,
  onClose,
  title,
  description,
  children,
  className = "",
}: ModalProps) {
  const dialog = useRef<HTMLDivElement>(null);
  // Read while rendering: by the time an effect runs, an `autoFocus` field
  // inside has already taken focus from the control that opened this.
  const opener = useRef<Element | null>(null);
  const wasOpen = useRef(false);
  if (isOpen && !wasOpen.current) opener.current = document.activeElement;
  wasOpen.current = isOpen;

  useEffect(() => {
    const node = dialog.current;
    if (!isOpen || !node) return;
    if (!dialogs.length) {
      previousOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    }
    const entry = { node, opener: opener.current };
    dialogs.push(entry);
    if (!node.contains(document.activeElement)) node.focus({ preventScroll: true });
    return () => {
      dialogs.splice(dialogs.indexOf(entry), 1);
      if (!dialogs.length) document.body.style.overflow = previousOverflow;
      // A dialog opened from this one may outlive it.
      for (const other of dialogs) {
        if (node.contains(other.opener)) other.opener = entry.opener;
      }
      // Still on the page: StrictMode's rehearsal, not a close
      if (node.isConnected) return;
      const active = document.activeElement;
      if (active && active !== document.body) return;
      const top = dialogs.at(-1)?.node;
      const target = top && !top.contains(entry.opener) ? top : entry.opener;
      if (target instanceof HTMLElement) target.focus({ preventScroll: true });
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      const node = dialog.current;
      // Only the dialog on top answers the keyboard
      const open = document.querySelectorAll('[aria-modal="true"]');
      if (!node || open[open.length - 1] !== node) return;
      if (e.key === "Escape") onClose();
      if (e.key !== "Tab") return;
      const stops = node.querySelectorAll<HTMLElement>(FOCUSABLE);
      const active = document.activeElement;
      const edge = e.shiftKey ? stops[0] : stops[stops.length - 1];
      if (active === edge || active === node || !node.contains(active)) {
        e.preventDefault();
        (e.shiftKey ? stops[stops.length - 1] : stops[0])?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-canvas/80 p-0 animate-fade-in sm:items-center sm:p-4"
      onClick={onClose}
      role="presentation"
    >
      <div
        ref={dialog}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={`border max-h-[90dvh] w-full max-w-md overflow-y-auto overscroll-contain break-words rounded-t-card border-line bg-raised p-6 shadow-lift animate-scale-in focus-visible:ring-0 focus-visible:ring-offset-0 sm:rounded-card ${className}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-5 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 className="text-xl font-semibold text-white">{title}</h2>
            {description && (
              <p className="mt-1 text-sm text-muted">{description}</p>
            )}
          </div>
          <button
            onClick={onClose}
            className="-mr-1 -mt-1 shrink-0 rounded-control p-2 text-muted transition-colors hover:bg-line hover:text-white"
            aria-label="Close"
          >
            <FiX size={18} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
