import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { FiX } from "react-icons/fi";
import { useDrawer } from "./useDrawer";
import { useUiStore } from "./uiStore";

/**
 * Secondary navigation column — the DM list, the guild channel list.
 *
 * A permanent column from `lg` up, a slide-over drawer below it. Navigating
 * closes the drawer, because on a phone every link in here leads somewhere
 * that replaces the panel anyway.
 */
export default function SidePanel({
  children,
  label,
  tourId,
  inline = false,
}: {
  children: React.ReactNode;
  label: string;
  /** Anchors a tour step to the panel. See src/tour/steps.ts. */
  tourId?: string;
  /**
   * Below `lg`, render as the page itself instead of a drawer. For a route
   * where the panel *is* the content, like a guild with no channel picked:
   * as a closed drawer beside an empty state, the only way in is hidden.
   */
  inline?: boolean;
}) {
  const { panelOpen, setPanelOpen, setHasPanel } = useUiStore();
  const { pathname } = useLocation();

  // Inline, the panel is already on screen, so there is nothing to open.
  useEffect(() => {
    setHasPanel(!inline);
    return () => setHasPanel(false);
  }, [inline, setHasPanel]);

  useEffect(() => {
    setPanelOpen(false);
  }, [pathname, setPanelOpen]);

  const drawer = useDrawer<HTMLElement>(panelOpen && !inline, () => setPanelOpen(false));

  if (inline) {
    return (
      <aside
        aria-label={label}
        data-tour={tourId}
        className="flex w-full shrink-0 flex-col bg-surface lg:w-64 lg:border-r lg:border-line"
      >
        {children}
      </aside>
    );
  }

  return (
    <>
      {panelOpen && (
        <div
          className="fixed inset-0 z-30 bg-canvas/70 animate-fade-in lg:hidden"
          onClick={() => setPanelOpen(false)}
          role="presentation"
        />
      )}

      {/* `invisible` when closed, or Tab walks through links that are off screen */}
      <aside
        ref={drawer}
        tabIndex={-1}
        aria-label={label}
        data-tour={tourId}
        className={`fixed inset-y-0 left-0 z-40 flex w-[17rem] shrink-0 flex-col border-r border-line bg-surface duration-300 ease-out focus-visible:ring-0 focus-visible:ring-offset-0 lg:visible lg:static lg:z-auto lg:w-64 lg:translate-x-0 lg:bg-surface ${
          panelOpen
            ? "translate-x-0 transition-transform"
            : "invisible -translate-x-full transition-[transform,visibility]"
        }`}
      >
        <button
          onClick={() => setPanelOpen(false)}
          aria-label="Close menu"
          className="absolute right-3 top-3 rounded-control p-2 text-muted hover:bg-raised hover:text-white lg:hidden"
        >
          <FiX size={18} />
        </button>
        {children}
      </aside>
    </>
  );
}
