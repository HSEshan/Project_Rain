import { Link } from "react-router-dom";
import Badge from "../shared/Badge";

export interface SideBarButtonProps {
  to?: string;
  children?: React.ReactNode;
  label: string;
  /** Visible tooltip, when the accessible label carries more (counts). */
  tooltip?: string;
  onClick?: () => void;
  active?: boolean;
  badge?: number;
  /** Danger styling for destructive actions like logout. */
  destructive?: boolean;
  /** Anchors a tour step to this button. See src/tour/steps.ts. */
  tourId?: string;
}

/**
 * One rail destination. Renders a Link when it navigates and a button when it
 * acts — a `Link to=""` would navigate to the current route and race whatever
 * the click handler is doing.
 */
export default function SideBarButton({
  to,
  children,
  label,
  tooltip,
  onClick,
  active,
  badge,
  destructive,
  tourId,
}: SideBarButtonProps) {
  const className = `group relative flex h-11 w-11 items-center justify-center rounded-xl transition-[color,background-color,border-color,box-shadow,filter,opacity] duration-200 ${
    active
      ? "bg-gradient-to-br from-rain-400/20 to-iris-400/10 text-rain-300 ring-1 ring-inset ring-rain-400/30"
      : destructive
      ? "text-ink-400 hover:bg-red-500/10 hover:text-red-300"
      : "text-ink-400 hover:bg-white/[0.07] hover:text-white"
  }`;

  const inner = (
    <>
      {children}
      {!!badge && (
        <Badge count={badge} className="absolute -right-1 -top-1" />
      )}
      {/* Active pill on the rail edge, the way Discord marks the current server.
          Rail only: in the bottom bar there is no edge, and it floats beside
          the icon as a stray mark. */}
      <span
        className={`absolute -left-2 hidden h-5 w-1 rounded-r-full bg-rain-400 transition-opacity duration-200 lg:block ${
          active ? "opacity-100" : "opacity-0 group-hover:opacity-40"
        }`}
      />
      {/* Tooltip. Pointer-events-none so it never eats the click. */}
      <span className="pointer-events-none absolute left-full z-50 ml-3 hidden whitespace-nowrap rounded-lg border border-white/10 bg-ink-800 px-2.5 py-1.5 text-xs font-medium text-white opacity-0 shadow-lift transition-opacity duration-150 group-hover:opacity-100 lg:block">
        {tooltip ?? label}
      </span>
    </>
  );

  return to ? (
    <Link
      to={to}
      className={className}
      aria-label={label}
      onClick={onClick}
      data-tour={tourId}
    >
      {inner}
    </Link>
  ) : (
    <button
      type="button"
      onClick={onClick}
      className={className}
      aria-label={label}
      data-tour={tourId}
    >
      {inner}
    </button>
  );
}
