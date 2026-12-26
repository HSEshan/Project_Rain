import { forwardRef, useId } from "react";

export interface InputProps
  extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  hint?: string;
  error?: string;
  icon?: React.ReactNode;
}

const FIELD =
  "w-full rounded-control border bg-surface px-3.5 text-[15px] text-white placeholder-muted transition-colors focus:border-mist focus:outline-none focus:ring-1 focus:ring-mist";

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
  { label, hint, error, icon, className = "", id, ...props },
  ref
) {
  // useId last: a label with neither an id nor a name to point at is a
  // label for nothing, which is how two fields here lost theirs.
  const fallbackId = useId();
  const inputId = id ?? props.name ?? fallbackId;
  const noteId = `${fallbackId}-note`;
  return (
    <div className="space-y-1.5">
      {label && (
        <label
          htmlFor={inputId}
          className="block text-xs font-medium text-fog"
        >
          {label}
        </label>
      )}
      <div className="relative">
        {icon && (
          <span className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted">
            {icon}
          </span>
        )}
        <input
          ref={ref}
          id={inputId}
          className={`${FIELD} h-11 ${icon ? "pl-10" : ""} ${
            error ? "border-danger/50" : "border-line"
          } ${className}`}
          aria-invalid={error ? true : undefined}
          aria-describedby={error || hint ? noteId : undefined}
          {...props}
        />
      </div>
      {error ? (
        <p id={noteId} role="alert" className="text-xs text-danger">{error}</p>
      ) : (
        hint && <p id={noteId} className="text-xs text-muted">{hint}</p>
      )}
    </div>
  );
});

export const Textarea = forwardRef<
  HTMLTextAreaElement,
  React.TextareaHTMLAttributes<HTMLTextAreaElement> & { label?: string }
>(function Textarea({ label, className = "", id, ...props }, ref) {
  const fallbackId = useId();
  const areaId = id ?? props.name ?? fallbackId;
  return (
    <div className="space-y-1.5">
      {label && (
        <label
          htmlFor={areaId}
          className="block text-xs font-medium text-fog"
        >
          {label}
        </label>
      )}
      <textarea
        ref={ref}
        id={areaId}
        className={`${FIELD} resize-none border-line py-2.5 ${className}`}
        {...props}
      />
    </div>
  );
});
