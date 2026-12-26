import Badge from "../shared/Badge";

interface CardProps {
  title: string;
  body?: string;
  icon: React.ReactNode;
  onClick: () => void;
  /** Rendered as a count bubble; hidden when zero or undefined. */
  badge?: number;
}

export default function Card({ title, body, icon, onClick, badge }: CardProps) {
  return (
    <button
      onClick={onClick}
      className="group relative flex items-start gap-4 rounded-card border border-line bg-surface p-5 text-left transition-colors hover:border-line-strong hover:bg-raised"
    >
      <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-control border border-line bg-raised text-mist transition-colors group-hover:text-white">
        {icon}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="font-semibold text-white">{title}</span>
          <Badge count={badge} />
        </span>
        {body && (
          <span className="mt-1 block text-sm leading-relaxed text-muted">
            {body}
          </span>
        )}
      </span>
    </button>
  );
}
