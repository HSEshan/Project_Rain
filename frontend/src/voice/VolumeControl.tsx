import { useEffect, useRef, useState } from "react";
import { FiSliders } from "react-icons/fi";
import { useUserStore } from "../shared/userStore";
import { useVoiceStore } from "./voiceStore";

/**
 * The sound of a call in one popover: output volume, master and per person,
 * and noise cancellation for your own microphone.
 *
 * One panel rather than a slider per participant tile, for two reasons. A DM
 * call has no tiles at all — it is a strip above the composer — and putting the
 * control in only one of the two places would mean the person who is too loud
 * is adjustable in a guild channel and not in a call. And a slider that lives
 * inside a hover state is a slider people discover by accident.
 *
 * Volume is a fact about your speakers and the room
 * you are sitting in, so nothing is sent to the server and nobody else is told:
 * turning someone down is not muting them, and they should not find out.
 *
 * The sliders only show when there is somebody to hear.
 *
 * The icon is a slider rather than a speaker on purpose: deafen already owns
 * the speaker glyph, and two buttons side by side showing the same picture is
 * how you get a person muting themselves when they meant to turn someone down.
 */
export default function VolumeControl({ compact = false }: { compact?: boolean }) {
  const {
    audible,
    outputVolume,
    userVolumes,
    setOutputVolume,
    setUserVolume,
    noiseFilter,
    noiseFilterBusy,
    toggleNoiseFilter,
  } = useVoiceStore();
  const users = useUserStore((state) => state.users);
  const [open, setOpen] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;

    const onPointerDown = (event: MouseEvent) => {
      if (!container.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (container.current?.contains(document.activeElement)) trigger.current?.focus();
      setOpen(false);
    };

    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const size = compact ? "h-9 w-9" : "h-11 w-11 sm:h-12 sm:w-12";
  const icon = compact ? 15 : 17;

  return (
    <div ref={container} className="relative">
      <button
        ref={trigger}
        onClick={() => setOpen((wasOpen) => !wasOpen)}
        title="Sound settings"
        aria-label="Sound settings"
        aria-expanded={open}
        className={`flex ${size} items-center justify-center rounded-full transition-colors ${
          open
            ? "bg-line-strong text-white"
            : "bg-line text-mist hover:bg-line-strong"
        }`}
      >
        <FiSliders size={icon} />
      </button>

      {open && (
        <div
          // Anchored to the button's right edge, not centred on it. Centred
          // was the first attempt and half the panel fell off the right of the
          // viewport in the call bar, where this button sits a few pixels from
          // the edge of the screen. Opening leftwards fits in both bars and on
          // a phone.
          className="absolute border bottom-full right-0 z-30 mb-3 max-h-[50dvh] w-64 overflow-y-auto overscroll-contain rounded-card border-line bg-raised p-3.5 shadow-lift animate-scale-in"
          role="dialog"
          aria-label="Sound settings"
        >
          <button
            type="button"
            role="switch"
            aria-checked={noiseFilter}
            aria-busy={noiseFilterBusy}
            disabled={noiseFilterBusy}
            onClick={() => void toggleNoiseFilter()}
            className="flex w-full items-center justify-between gap-3 text-left"
          >
            <span>
              <span className="block text-sm text-mist">Noise cancellation (experimental)</span>
              <span className="block text-[11px] text-muted">
                {noiseFilterBusy
                  ? "Getting ready…"
                  : "Takes typing, clicks and background noise out of your voice. Uses extra processing power: turn it off if your device slows down or your voice breaks up."}
              </span>
            </span>
            <span
              aria-hidden
              className={`flex h-5 w-9 shrink-0 items-center rounded-full border p-0.5 transition-colors ${
                noiseFilter ? "justify-end border-white bg-white" : "border-line-strong bg-line"
              }`}
            >
              <span
                className={`h-3.5 w-3.5 rounded-full ${noiseFilter ? "bg-canvas" : "bg-fog"}`}
              />
            </span>
          </button>

          {audible.length > 0 && (
            <div className="mt-3 border-t border-line pt-3">
              <VolumeSlider
                label="Output"
                value={outputVolume}
                onChange={setOutputVolume}
              />

              <div className="mt-3 space-y-3 border-t border-line pt-3">
                {audible.map((userId) => (
                  <VolumeSlider
                    key={userId}
                    label={users[userId]?.username ?? "…"}
                    // Nobody has turned this person up or down yet, and full is the
                    // only sensible default for that.
                    value={userVolumes[userId] ?? 1}
                    onChange={(value) => setUserVolume(userId, value)}
                  />
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function VolumeSlider({
  label,
  value,
  onChange,
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
}) {
  const percent = Math.round(value * 100);

  return (
    <label className="block">
      <span className="mb-1 flex items-center justify-between gap-2 text-[11px]">
        <span className="truncate text-fog">{label}</span>
        <span className="shrink-0 tabular-nums text-muted">{percent}%</span>
      </span>
      <input
        type="range"
        min={0}
        max={100}
        step={1}
        value={percent}
        // The slider speaks in percent because that is what the label shows;
        // the store speaks in 0 to 1 because that is what `element.volume`
        // takes. One conversion, here, rather than two units in the store.
        onChange={(event) => onChange(Number(event.target.value) / 100)}
        aria-label={`${label} volume`}
        className="slider"
      />
    </label>
  );
}
