/** Unread count. White is what unread means everywhere. Renders nothing at zero so callers can pass a raw length. */
export default function Badge({
  count,
  className = "",
}: {
  count?: number;
  className?: string;
}) {
  if (!count) return null;
  return (
    <span
      className={`inline-flex h-5 min-w-[1.25rem] items-center justify-center rounded-full bg-white px-1.5 text-[11px] font-semibold text-canvas ${className}`}
    >
      {count > 99 ? "99+" : count}
    </span>
  );
}
