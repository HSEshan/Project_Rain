import { useEffect, useState } from "react";
import { getDemoStatus, type DemoStatus } from "./apiClient";

// One request per page load, shared by every caller (the nav, the hero and the
// status pill all ask). A failed answer is not cached, so a remount retries.
let inflight: Promise<DemoStatus> | null = null;

export function useDemoStatus(): DemoStatus | null {
  const [status, setStatus] = useState<DemoStatus | null>(null);
  useEffect(() => {
    let cancelled = false;
    inflight ??= getDemoStatus().then((s) => {
      if (!s.reachable) inflight = null;
      return s;
    });
    inflight.then((s) => {
      if (!cancelled) setStatus(s);
    });
    return () => {
      cancelled = true;
    };
  }, []);
  return status;
}
