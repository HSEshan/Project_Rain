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
  const className = `group relative flex h-11 w-11 items-center justify-center rounded-control transition-colors duration-150 ${
    active
      ? "bg-line text-white"
      : destructive
      ? "text-muted hover:bg-danger/10 hover:text-danger"
      : "text-muted hover:bg-raised hover:text-white"
  }`;

  const inner = (
    <>
      {children}
      {!!badge && (
        <Badge count={badge} className="absolute -right-1 -top-1" />
      )}
      {/* The selected mark, on the rail only: a bottom bar has no edge for it */}
      {active && (
        <span className="absolute -left-3 hidden h-5 w-0.5 rounded-full bg-white lg:block" />
      )}
      {/* Tooltip. Pointer-events-none so it never eats the click. */}
      <span className="pointer-events-none absolute left-full z-50 ml-3 hidden whitespace-nowrap rounded-control border border-line bg-raised px-2.5 py-1.5 text-xs font-medium text-white opacity-0 shadow-lift transition-opacity duration-150 group-hover:opacity-100 lg:block">
        {tooltip ?? label}
      </span>
    </>
  );

  return to ? (
    <Link
      to={to}
      className={className}
      aria-label={label}
      aria-current={active ? "page" : undefined}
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
