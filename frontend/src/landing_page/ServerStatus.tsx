import { useDemoStatus } from "../demo/useDemoStatus";

/**
 * What the API said when this page asked, not a decoration. It used to read
 * "Server Online" whatever was true. Nothing renders until the answer is in.
 */
export default function ServerStatus() {
  const status = useDemoStatus();
  if (!status) return <span className="block h-[30px]" aria-hidden />;

  const up = status.reachable;
  return (
    <span
      role="status"
      className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.04] px-3.5 py-1.5 text-xs text-ink-200"
    >
      <span
        aria-hidden
        className={`h-1.5 w-1.5 rounded-full ${up ? "bg-emerald-400" : "bg-amber-400"}`}
      />
      {up ? "Server online" : "Server not answering right now"}
    </span>
  );
}
