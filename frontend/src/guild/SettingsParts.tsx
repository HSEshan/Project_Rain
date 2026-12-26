export function ErrorNote({ text }: { text: string }) {
  if (!text) return null;
  return (
    <p role="alert" className="rounded-control border border-danger/25 bg-danger/10 px-3.5 py-2.5 text-sm text-danger">
      {text}
    </p>
  );
}

export function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <h3 className="text-xs font-medium text-fog">
      {children}
    </h3>
  );
}
