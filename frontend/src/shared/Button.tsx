import { forwardRef } from "react";
import { Link } from "react-router-dom";

type Variant = "primary" | "secondary" | "ghost" | "danger" | "subtle";
type Size = "sm" | "md" | "lg";

const VARIANTS: Record<Variant, string> = {
  // The one coloured control. At most one per view, for its main action.
  primary: "bg-accent font-semibold text-canvas hover:bg-accent-hover",
  secondary:
    "border border-line-strong text-mist hover:border-muted hover:bg-line/60 hover:text-white",
  ghost: "text-fog hover:bg-line hover:text-white",
  subtle: "bg-line text-mist hover:bg-line-strong hover:text-white",
  danger:
    "border border-danger/40 text-danger hover:border-danger/60 hover:bg-danger/10",
};

const SIZES: Record<Size, string> = {
  sm: "h-8 px-3 text-xs gap-1.5 rounded-control",
  md: "h-10 px-4 text-sm gap-2 rounded-control",
  lg: "h-12 px-6 text-[15px] gap-2.5 rounded-control",
};

const BASE =
  "inline-flex items-center justify-center whitespace-nowrap font-medium transition-colors duration-150 disabled:opacity-50 disabled:pointer-events-none select-none";

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  /** Renders a react-router Link styled as a button. */
  to?: string;
  /**
   * Renders an external anchor styled as a button, opened in a new tab.
   * Use this rather than `to` for anything outside the SPA — the router would
   * try to resolve an absolute URL as a route.
   */
  href?: string;
  loading?: boolean;
  icon?: React.ReactNode;
  full?: boolean;
}

/**
 * The one button in the app. Every other component styles itself through this
 * so hover, focus, disabled and loading behave identically everywhere.
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  function Button(
    {
      variant = "secondary",
      size = "md",
      to,
      href,
      loading,
      icon,
      full,
      className = "",
      children,
      disabled,
      ...props
    },
    ref
  ) {
    const classes = `${BASE} ${VARIANTS[variant]} ${SIZES[size]} ${
      full ? "w-full" : ""
    } ${className}`;

    const inner = (
      <>
        {loading ? (
          <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent" />
        ) : (
          icon
        )}
        <span>{children}</span>
      </>
    );

    if (href) {
      return (
        // noreferrer as well as noopener: the target should not learn which
        // page sent it, and old browsers only honour the pair together.
        <a
          href={href}
          target="_blank"
          rel="noreferrer noopener"
          className={classes}
        >
          {inner}
        </a>
      );
    }

    if (to) {
      return (
        <Link to={to} className={classes}>
          {inner}
        </Link>
      );
    }

    return (
      <button
        ref={ref}
        className={classes}
        disabled={disabled || loading}
        {...props}
      >
        {inner}
      </button>
    );
  }
);
