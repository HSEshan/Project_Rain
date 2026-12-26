import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { FiArrowLeft, FiCheck } from "react-icons/fi";
import Logo from "../landing_page/Logo";
import LoginForm from "./LoginForm";
import SignupForm from "./SignupForm";

const SELLING_POINTS = [
  "Direct and group messages, live without a refresh",
  "Guilds with text and voice channels, roles and invite links",
  "Voice and video calls on a self-hosted SFU",
];

export default function AuthPage() {
  // "Create an account" on the landing page links here with ?mode=signup
  const [params] = useSearchParams();
  const [isLogin, setIsLogin] = useState(params.get("mode") !== "signup");

  return (
    <div className="flex min-h-screen bg-canvas">
      {/* Brand rail. Hidden below lg — on a phone the form is the whole job. */}
      <aside className="hidden w-[46%] flex-col justify-between border-r border-line bg-surface p-12 lg:flex">
        <Link to="/" className="w-fit">
          <Logo size={30} />
        </Link>

        <div className="max-w-md">
          <h1 className="text-balance text-4xl font-semibold leading-tight text-white">
            Real-time chat and voice, built to scale.
          </h1>
          <ul className="mt-8 space-y-3.5">
            {SELLING_POINTS.map((point) => (
              <li key={point} className="flex items-start gap-3 text-fog">
                <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-line text-white">
                  <FiCheck size={12} />
                </span>
                <span className="text-[15px] text-pretty">{point}</span>
              </li>
            ))}
          </ul>
        </div>

        <p className="font-mono text-xs text-muted">
          8 services · WebRTC/UDP media · self-hosted
        </p>
      </aside>

      <main className="flex flex-1 flex-col px-5 py-8 sm:px-8">
        <div className="flex items-center justify-between lg:justify-end">
          <Link to="/" className="lg:hidden">
            <Logo size={26} />
          </Link>
          <Link
            to="/"
            className="inline-flex items-center gap-1.5 rounded-control px-2 py-1.5 text-sm text-muted transition-colors hover:text-white"
          >
            <FiArrowLeft size={15} /> Back
          </Link>
        </div>

        <div className="flex flex-1 items-center justify-center">
          <div className="w-full max-w-sm py-10">
            <div key={isLogin ? "login" : "signup"} className="animate-fade-up">
              {isLogin ? (
                <LoginForm />
              ) : (
                <SignupForm onDone={() => setIsLogin(true)} />
              )}
            </div>

            <p className="mt-8 text-center text-sm text-muted">
              {isLogin ? "New to Rain?" : "Already have an account?"}{" "}
              <button
                className="font-medium text-white underline decoration-line-strong underline-offset-4 transition-colors hover:decoration-white"
                onClick={() => setIsLogin((prev) => !prev)}
              >
                {isLogin ? "Create an account" : "Sign in"}
              </button>
            </p>
          </div>
        </div>
      </main>
    </div>
  );
}
