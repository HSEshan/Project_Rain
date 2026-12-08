import { FiUserPlus } from "react-icons/fi";
import DemoLoginButton from "../demo/DemoLoginButton";
import { Button } from "../shared/Button";
import Logo from "./Logo";
import Reveal from "./Reveal";

export default function LandingFooter() {
  return (
    <>
      <section className="relative overflow-hidden px-5 py-24 sm:px-8">
        <Reveal className="relative mx-auto max-w-2xl text-center">
          <h2 className="text-balance text-3xl font-bold text-white sm:text-5xl">
            Make a room. Say something.
          </h2>
          <p className="mx-auto mt-5 max-w-lg text-pretty text-ink-300">
            Free, self-hosted, and running right now. Look around in the demo,
            or make an account and bring someone with you.
          </p>
          <div className="mt-9 flex flex-col items-center justify-center gap-3 sm:flex-row">
            <DemoLoginButton variant="primary" size="lg" />
            <Button
              to="/login?mode=signup"
              variant="secondary"
              size="lg"
              icon={<FiUserPlus />}
            >
              Create an account
            </Button>
          </div>
        </Reveal>
      </section>

      <footer className="border-t border-white/[0.06] px-5 py-10 sm:px-8">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-5 sm:flex-row">
          <Logo size={22} />
          <p className="text-center text-xs text-ink-400">
            A portfolio project: chat, guilds and a self-hosted SFU.
          </p>
          <div className="flex gap-1 text-xs text-ink-300">
            <a href="#features" className="inline-flex h-9 items-center rounded-lg px-2.5 transition-colors hover:text-white">
              Features
            </a>
            <a href="#architecture" className="inline-flex h-9 items-center rounded-lg px-2.5 transition-colors hover:text-white">
              Architecture
            </a>
            <a href="#voice" className="inline-flex h-9 items-center rounded-lg px-2.5 transition-colors hover:text-white">
              Voice
            </a>
          </div>
        </div>
      </footer>
    </>
  );
}
