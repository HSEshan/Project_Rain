import { useEffect, useRef } from "react";

/**
 * Keyboard behaviour for a slide-over panel: focus moves in when it opens and
 * back to whatever opened it when it closes, and Escape closes it.
 */
export function useDrawer<T extends HTMLElement>(open: boolean, onClose: () => void) {
  const panel = useRef<T>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    if (!open) return;
    const node = panel.current;
    const opener = document.activeElement;
    // Not from under a dialog on top, such as the tour, which opens drawers
    if (!document.querySelector('[aria-modal="true"]')) {
      node?.focus({ preventScroll: true });
    }

    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      // A dialog on top goes first
      if (document.querySelector('[aria-modal="true"]')) return;
      close.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const active = document.activeElement;
      const lost = !active || active === document.body || node?.contains(active);
      if (lost && opener instanceof HTMLElement) opener.focus({ preventScroll: true });
    };
  }, [open]);

  return panel;
}
