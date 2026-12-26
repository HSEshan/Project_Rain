import { FiMenu } from "react-icons/fi";
import ConnectionDot from "./ConnectionDot";
import { useUiStore } from "./uiStore";

/**
 * Header strip for a main view. Owns the only control that opens the side
 * panel on small screens, so no view has to think about the drawer. The control
 * only renders when a `SidePanel` is mounted, which it reports to `uiStore`.
 */
export default function ViewHeader({
  icon,
  title,
  subtitle,
  actions,
}: {
  icon?: React.ReactNode;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  const setPanelOpen = useUiStore((state) => state.setPanelOpen);
  const hasPanel = useUiStore((state) => state.hasPanel);

  return (
    <header className="flex h-14 shrink-0 items-center gap-3 border-b border-line px-3 sm:px-5">
      {hasPanel && (
        <button
          onClick={() => setPanelOpen(true)}
          aria-label="Open menu"
          className="-ml-1 rounded-control p-2 text-fog transition-colors hover:bg-raised hover:text-white lg:hidden"
        >
          <FiMenu size={18} />
        </button>
      )}

      {icon && <span className="shrink-0 text-muted">{icon}</span>}

      <div className="min-w-0 flex-1">
        <h1 className="truncate text-[15px] font-semibold text-white">
          {title}
        </h1>
        {subtitle && (
          <p className="truncate text-xs text-muted">{subtitle}</p>
        )}
      </div>

      {/* The rail carries this on desktop; on mobile the rail is a bottom bar
          with no room for it, so it lives here instead. */}
      <ConnectionDot className="shrink-0 lg:hidden" />

      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  );
}
