/** Wordmark + droplet. Used by the landing nav, the auth page and the app rail. */
export default function Logo({
  size = 28,
  withText = true,
  className = "",
}: {
  size?: number;
  withText?: boolean;
  className?: string;
}) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <svg
        width={size}
        height={size}
        viewBox="0 0 32 32"
        fill="none"
        aria-hidden
        className="shrink-0"
      >
        {/* A droplet, drawn as a rotated square with three rounded corners */}
        <path
          d="M16 3.5c4.6 4.3 9.5 8.7 9.5 14.1A9.5 9.5 0 0 1 16 27.1a9.5 9.5 0 0 1-9.5-9.5C6.5 12.2 11.4 7.8 16 3.5Z"
          className="fill-accent"
        />
        <circle cx="12.6" cy="19.4" r="2.6" className="fill-canvas" fillOpacity="0.45" />
      </svg>
      {withText && (
        <span className="text-[19px] font-semibold tracking-tight text-white">
          Rain
        </span>
      )}
    </span>
  );
}
