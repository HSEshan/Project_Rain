import { useState } from "react";
import { Button } from "../shared/Button";
import { errorText } from "../shared/errors";
import { AUDIT_PAGE, getAuditLog, type AuditEntry } from "./apiClient";
import { auditActor, auditText } from "./auditText";
import { ErrorNote, SectionTitle } from "./SettingsParts";

/** Who did what in this guild. Loaded when asked for: most visits to the settings are not about it. */
export default function GuildAuditLog({ guildId }: { guildId: string }) {
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = async (before?: number) => {
    setBusy(true);
    setError("");
    try {
      const page = await getAuditLog(guildId, before);
      setEntries((shown) => (before ? [...(shown ?? []), ...page] : page));
      setMore(page.length === AUDIT_PAGE);
    } catch (err) {
      setError(errorText(err, "Could not load the audit log."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <SectionTitle>Audit log</SectionTitle>
        <Button type="button" size="sm" variant="ghost" loading={busy} onClick={() => void load()}>
          {entries ? "Refresh" : "Show"}
        </Button>
      </div>
      <p className="text-xs text-ink-400">
        Who changed the guild, its channels and its members. Kept for 90 days.
      </p>
      <ErrorNote text={error} />
      {entries?.length === 0 && <p className="text-sm text-ink-400">Nothing yet.</p>}
      {!!entries?.length && (
        <ul className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {entries.map((entry) => (
            <li key={entry.id} className="text-sm text-ink-300 [overflow-wrap:anywhere]">
              <span className="text-white">{auditActor(entry)}</span> {auditText(entry)}
              <time dateTime={entry.created_at} className="block text-xs text-ink-400">
                {new Date(entry.created_at).toLocaleString(undefined, {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}
              </time>
            </li>
          ))}
          {more && (
            <li>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => void load(entries[entries.length - 1].id)}
              >
                Show older
              </Button>
            </li>
          )}
        </ul>
      )}
    </section>
  );
}
