import { useDemoStatus } from "../demo/useDemoStatus";

/** Only speaks up when the API did not answer: then the buttons will not work. */
export default function ServerStatus() {
  const status = useDemoStatus();
  if (!status || status.reachable) return null;

  return (
    <span
      role="status"
      className="mb-7 inline-flex items-center gap-2 rounded-full border border-line bg-surface px-3.5 py-1.5 text-xs text-mist"
    >
      <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-warn" />
      Server not answering right now
    </span>
  );
}
