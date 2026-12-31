import { FiCheck, FiMic, FiPhoneOff, FiVolume2 } from "react-icons/fi";
import Avatar from "../shared/Avatar";

const POINTS = [
  "One upstream per person, however many are listening",
  "What each person may publish is fixed in their join token, so a modified client cannot send anything else",
  "Presence driven by signed webhooks, so a dropped connection clears itself",
  "TCP fallback for networks that block UDP",
];

const TILES = [
  { name: "eshan", speaking: true },
  { name: "miley", speaking: false },
  { name: "sam", speaking: true },
  { name: "júlia", speaking: false },
];

export default function VoiceShowcase() {
  return (
    <section id="voice" className="mx-auto max-w-6xl px-5 py-24 sm:px-8">
      <div className="grid items-center gap-12 lg:grid-cols-2 lg:gap-16">
        <div>
          <h2 className="text-balance text-3xl font-medium text-white sm:text-[40px] sm:leading-tight">
            Voice and video on a self-hosted SFU
          </h2>
          <p className="mt-5 text-pretty leading-relaxed text-fog">
            Every participant sends one stream up and receives one per speaker,
            so the room does not get heavier for each person as it fills. Tested
            between two people in different states for two hours, with ICE
            selecting UDP in 39ms.
          </p>
          <ul className="mt-7 space-y-3">
            {POINTS.map((point) => (
              <li key={point} className="flex gap-3 text-sm text-mist">
                <FiCheck
                  className="mt-0.5 shrink-0 text-fog"
                  size={16}
                  aria-hidden
                />
                <span className="text-pretty">{point}</span>
              </li>
            ))}
          </ul>
        </div>

        <div>
          <figure>
          {/* A drawing, not a screenshot: these people and this call are made
              up, so it says so underneath. */}
          <div aria-hidden className="rounded-card border border-line bg-surface p-6 sm:p-8">
            <div className="mb-6 flex items-center gap-2">
              <FiVolume2 className="text-live" size={16} />
              <span className="text-sm font-medium text-white">
                general-voice
              </span>
              <span className="ml-auto font-mono text-[11px] text-muted">
                udp · 39ms
              </span>
            </div>

            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {TILES.map((tile) => (
                <div
                  key={tile.name}
                  className={`flex flex-col items-center gap-2.5 rounded-control border p-4 transition-colors ${
                    tile.speaking
                      ? "border-line-strong bg-raised"
                      : "border-line"
                  }`}
                >
                  <Avatar name={tile.name} speaking={tile.speaking} />
                  <span className="max-w-full truncate text-xs text-mist">
                    {tile.name}
                  </span>
                  <span className={`text-xs ${tile.speaking ? "text-live" : "invisible"}`}>
                    Speaking
                  </span>
                </div>
              ))}
            </div>

            <div className="mt-6 flex items-center justify-center gap-3">
              <span className="flex h-11 w-11 items-center justify-center rounded-full bg-line text-mist">
                <FiMic size={16} />
              </span>
              <span className="flex h-11 w-11 items-center justify-center rounded-full bg-line text-mist">
                <FiVolume2 size={16} />
              </span>
              <span className="flex h-11 w-11 items-center justify-center rounded-full bg-danger text-canvas">
                <FiPhoneOff size={16} />
              </span>
            </div>
          </div>
          <figcaption className="mt-3 text-center text-xs text-fog">
            Illustration. The demo guild's voice channels are the real thing.
          </figcaption>
          </figure>
        </div>
      </div>
    </section>
  );
}
