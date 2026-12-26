import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { FiPlay } from "react-icons/fi";
import { Button, type ButtonProps } from "../shared/Button";
import { useAuth } from "../auth/AuthContext";
import { useTourStore } from "../tour/tourStore";
import { postDemoLogin } from "./apiClient";
import { useDemoStatus } from "./useDemoStatus";
import { errorText } from "../shared/errors";

/**
 * One click into a working account, for someone who is not going to sign up.
 *
 * Renders nothing at all when the server has no demo (`DEMO_ENABLED` off), so
 * a private deployment of this codebase shows no trace of it. On success it
 * starts the orientation tour, because a visitor who has never seen the app is
 * exactly who the tour is for.
 */
export default function DemoLoginButton({
  size = "lg",
  variant = "secondary",
  full,
}: Pick<ButtonProps, "size" | "variant" | "full">) {
  const status = useDemoStatus();
  const available = status?.enabled ?? false;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const { login } = useAuth();
  const navigate = useNavigate();
  const startTour = useTourStore((state) => state.start);

  const handleClick = async () => {
    setLoading(true);
    setError("");
    try {
      // Loaded here, not at the top: it pulls in every store in the app, and
      // the landing page that renders this button needs none of them. Before the
      // request, which already switches the browser to the demo's cookies.
      const { resetAllStores } = await import("../shared/resetStores");
      const session = await postDemoLogin();
      // The visitor may already be signed in as themselves in this tab; the
      // stores are per-account and would otherwise leak across the switch.
      resetAllStores();
      login(session);
      startTour();
      navigate("/home");
    } catch (err) {
      setError(errorText(err, "Could not start the demo. Try again."));
      setLoading(false);
    }
  };

  // Not known yet: hold the button's space so the row does not jump when the
  // answer arrives, which on this page is after first paint.
  if (!status) {
    return (
      <div aria-hidden className={`invisible flex flex-col ${full ? "w-full" : ""}`}>
        <Button variant={variant} size={size} full={full} icon={<FiPlay />} tabIndex={-1}>
          Try the demo
        </Button>
      </div>
    );
  }
  if (!available) return null;

  return (
    <div className={`flex flex-col ${full ? "w-full" : ""}`}>
      <Button
        variant={variant}
        size={size}
        full={full}
        icon={<FiPlay />}
        loading={loading}
        onClick={handleClick}
      >
        {loading ? "Preparing demo" : "Try the demo"}
      </Button>
      {error && (
        <p role="alert" className="mt-2 max-w-xs text-xs text-danger">
          {error}
        </p>
      )}
    </div>
  );
}
