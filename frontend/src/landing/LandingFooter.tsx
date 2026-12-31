import { FiUserPlus } from "react-icons/fi";
import DemoLoginButton from "../demo/DemoLoginButton";
import { Button } from "../shared/Button";
import Logo from "./Logo";

export default function LandingFooter() {
  return (
    <>
      <section className="px-5 py-24 sm:px-8">
        <div className="mx-auto max-w-2xl text-center">
          <h2 className="text-balance text-3xl font-medium text-white sm:text-5xl">
            Make a room. Say something.
          </h2>
          <p className="mx-auto mt-5 max-w-lg text-pretty text-fog">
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
        </div>
      </section>

      <footer className="border-t border-line py-10">
        <div className="mx-auto flex max-w-6xl flex-col items-center justify-between gap-5 px-5 sm:flex-row sm:px-8">
          <Logo size={22} />
          <p className="text-center text-xs text-muted">
            A portfolio project: chat, guilds and a self-hosted SFU.
          </p>
          <div className="flex gap-1 text-xs text-fog">
            <a href="#features" className="inline-flex h-9 items-center rounded-control px-2.5 transition-colors hover:text-white">
              Features
            </a>
            <a href="#architecture" className="inline-flex h-9 items-center rounded-control px-2.5 transition-colors hover:text-white">
              Architecture
            </a>
            <a href="#voice" className="inline-flex h-9 items-center rounded-control px-2.5 transition-colors hover:text-white">
              Voice
            </a>
          </div>
        </div>
      </footer>
    </>
  );
}
