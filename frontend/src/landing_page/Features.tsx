import Reveal from "./Reveal";

/**
 * What a signed-in person can do, grouped the way the app is. Plain text on
 * purpose: this used to be six identical cards with an icon tile each, and it
 * had fallen three months behind the product. Update it when a feature ships;
 * the demo account is where a reader checks it.
 */
const GROUPS = [
  {
    title: "Conversations",
    items: [
      "Friends, direct messages and group DMs of up to ten",
      "Unread counts that follow you across tabs and devices",
      "Edit and delete, image attachments, paste a screenshot to send it",
    ],
  },
  {
    title: "Guilds",
    items: [
      "Text and voice channels, invites by name or by link",
      "Owner, admin, moderator and member, each allowed one clear set of things",
      "Bans, ownership transfer, and a member list that updates live",
    ],
  },
  {
    title: "Calls",
    items: [
      "Voice and camera video in guild channels, DMs and groups",
      "Incoming calls ring on every page, with a speaking indicator",
      "Per-person volume that stays on your device",
    ],
  },
  {
    title: "Underneath",
    items: [
      "Every change reaches other screens live, with no refresh",
      "A second tab never disconnects the first; a reconnect resyncs",
      "Sessions renew quietly, and stolen refresh tokens are detected",
    ],
  },
];

export default function Features() {
  return (
    <section id="features" className="relative mx-auto max-w-6xl px-5 py-24 sm:px-8">
      <Reveal className="max-w-2xl">
        <h2 className="text-balance text-3xl font-bold text-white sm:text-4xl">
          What it does today
        </h2>
        <p className="mt-4 text-pretty text-ink-300">
          All of it is in the demo account. Most of the work sits behind the
          message list, in what reaches everyone else's screen when something
          changes.
        </p>
      </Reveal>

      <div className="mt-12 grid gap-x-12 gap-y-10 sm:grid-cols-2">
        {GROUPS.map((group, i) => (
          <Reveal key={group.title} delay={([0, 70] as const)[i % 2]}>
            <h3 className="border-t border-white/10 pt-4 text-[17px] font-semibold text-white">
              {group.title}
            </h3>
            <ul className="mt-3 space-y-2">
              {group.items.map((item) => (
                <li key={item} className="text-pretty text-[15px] leading-relaxed text-ink-300">
                  {item}
                </li>
              ))}
            </ul>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
