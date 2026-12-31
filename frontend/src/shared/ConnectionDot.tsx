import { useWebSocket } from "../realtime/WebsocketProvider";

/**
 * Realtime socket state. The only always-visible signal that events are
 * actually flowing — a chat app that has silently stopped receiving looks
 * exactly like a quiet one.
 */
export default function ConnectionDot({
  withLabel = false,
  className = "",
}: {
  withLabel?: boolean;
  className?: string;
}) {
  const { isConnected } = useWebSocket();

  return (
    <span
      className={`inline-flex items-center gap-1.5 ${className}`}
      title={isConnected ? "Connected" : "Reconnecting…"}
    >
      <span
        className={`h-2 w-2 rounded-full transition-colors ${
          isConnected
            ? "bg-live"
            : "animate-pulse bg-warn"
        }`}
      />
      {withLabel && (
        <span className="text-xs text-muted">
          {isConnected ? "Live" : "Reconnecting"}
        </span>
      )}
    </span>
  );
}
