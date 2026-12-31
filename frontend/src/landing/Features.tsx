import { FiMessageCircle, FiPhone, FiUsers } from "react-icons/fi";

/** What ships today, a line each. Update it when a feature does. */
const FEATURES = [
  {
    icon: FiMessageCircle,
    title: "Chat",
    body: "Direct messages and groups, with images, edits and unread counts that follow you.",
  },
  {
    icon: FiUsers,
    title: "Servers",
    body: "Text and voice channels, invite links, and roles for the people who run them.",
  },
  {
    icon: FiPhone,
    title: "Calls",
    body: "Voice, video and screen sharing, with noise cancellation when you need it.",
  },
];

export default function Features() {
  return (
    <section id="features" className="mx-auto max-w-6xl px-5 pb-24 sm:px-8">
      <h2 className="sr-only">Features</h2>
      <div className="grid gap-x-12 gap-y-10 sm:grid-cols-3">
        {FEATURES.map(({ icon: Icon, title, body }) => (
          <div key={title}>
            <Icon size={20} className="text-mist" aria-hidden />
            <h3 className="mt-4 text-[17px] font-semibold text-white">{title}</h3>
            <p className="mt-2 text-pretty text-[15px] leading-relaxed text-fog">{body}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
