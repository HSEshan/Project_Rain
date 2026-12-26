/**
 * Core stack, shown in the hero rather than further down the page: it is the
 * first thing a technical reader looks for, and it should not need a scroll.
 * Kept to the parts that describe the system, not every library in the tree.
 */
const STACK = [
  "React",
  "TypeScript",
  "Tailwind",
  "FastAPI",
  "PostgreSQL",
  "Redis",
  "LiveKit",
  "Docker",
];

export default function TechStack() {
  return (
    <div className="flex flex-col gap-3">
      <span className="text-xs font-medium text-muted">
        Built with
      </span>
      <ul className="flex flex-wrap gap-2">
        {STACK.map((tech) => (
          <li
            key={tech}
            className="rounded-full border border-line px-3 py-1 text-xs text-fog"
          >
            {tech}
          </li>
        ))}
      </ul>
    </div>
  );
}
