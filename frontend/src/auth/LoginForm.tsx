import { useState, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { FiEye, FiEyeOff, FiLock, FiMail } from "react-icons/fi";
import { useAuth } from "../auth/AuthContext";
import { Button } from "../shared/Button";
import { Input } from "../shared/Input";
import { loginErrorText } from "../shared/errors";
import { consumeSessionExpired } from "../shared/session";
import { takeInvitePath } from "../guild/pendingInvite";
import { postLogin } from "./apiClient";

export default function LoginForm() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [loggingIn, setLoggingIn] = useState(false);
  const [showPassword, setShowPassword] = useState(false);

  const usernameRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);
  const [searchParams] = useSearchParams();
  const [error, setError] = useState("");
  // Read once on mount, and cleared as it is read: refreshing the login page
  // should not keep announcing a session that ended some time ago.
  const [expired] = useState(consumeSessionExpired);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoggingIn(true);
    try {
      // Loaded here so the public pages do not carry every store in the app
      const { resetAllStores } = await import("../shared/resetStores");
      const res = await postLogin(
        usernameRef.current?.value || "",
        passwordRef.current?.value || ""
      );
      // Someone else may still be signed in here: going back to the landing
      // page and signing in again never passes through a sign-out.
      resetAllStores();
      login(res.data);
      // Back should not land on a sign-in form while signed in
      navigate(takeInvitePath() ?? "/home", { replace: true });
    } catch (err) {
      setError(loginErrorText(err));
    } finally {
      setLoggingIn(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-5">
      <div>
        <h2 className="text-2xl font-bold text-white">Welcome back</h2>
        <p className="mt-1.5 text-sm text-ink-400">
          Sign in to pick up where you left off.
        </p>
      </div>

      {searchParams.get("signup") && (
        <p className="rounded-xl border border-emerald-500/25 bg-emerald-500/10 px-3.5 py-2.5 text-sm text-emerald-300">
          Account created. Sign in to continue.
        </p>
      )}

      {/* Set by SessionWatch. Without it, being bounced to this screen mid-use
          looks like the app forgot who you were for no reason. */}
      {expired && (
        <p className="rounded-xl border border-amber-500/25 bg-amber-500/10 px-3.5 py-2.5 text-sm text-amber-300">
          Your session expired. Sign in again to pick up where you left off.
        </p>
      )}

      <Input
        label="Email or username"
        name="username"
        type="text"
        autoComplete="username"
        placeholder="you@example.com"
        icon={<FiMail size={15} />}
        ref={usernameRef}
      />

      <div className="relative">
        <Input
          label="Password"
          name="password"
          type={showPassword ? "text" : "password"}
          autoComplete="current-password"
          placeholder="••••••••"
          icon={<FiLock size={15} />}
          ref={passwordRef}
        />
        <button
          type="button"
          onClick={() => setShowPassword((v) => !v)}
          className="absolute right-3 top-[30px] rounded-md p-1.5 text-ink-400 transition-colors hover:text-white"
          aria-label={showPassword ? "Hide password" : "Show password"}
        >
          {showPassword ? <FiEyeOff size={15} /> : <FiEye size={15} />}
        </button>
      </div>

      {error && (
        <p role="alert" className="rounded-xl border border-red-500/25 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-300">
          {error}
        </p>
      )}

      <Button type="submit" variant="primary" size="lg" full loading={loggingIn}>
        {loggingIn ? "Signing in…" : "Sign in"}
      </Button>
    </form>
  );
}
