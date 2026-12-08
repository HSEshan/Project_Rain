import { lazy, Suspense } from "react";
import { FiArrowDown, FiBookOpen, FiGithub, FiUserPlus } from "react-icons/fi";
import { Button } from "../shared/Button";
import DemoLoginButton from "../demo/DemoLoginButton";
import { useDemoStatus } from "../demo/useDemoStatus";
import { API_DOCS_URL, GIT_REPO_URL } from "../shared/links";
import ProductShot from "./ProductShot";
import ServerStatus from "./ServerStatus";
import TechStack from "./TechStack";

// Its own chunk with the WebGL library: decoration, fetched after the page
const Aurora = lazy(() => import("./Aurora"));

/**
 * Most visitors are deciding whether the project is real, so the first action
 * is the one that answers that in a click: the demo. Creating an account is
 * second, and the code and API docs sit below as links for the reader who
 * wants the source rather than the product.
 *
 * The headline is not animated in. It is the largest thing on the page, and a
 * fade delays the moment the browser counts it as painted.
 */
export default function Hero() {
  const demo = useDemoStatus();
  // Without a demo on this server, signing up is the main action
  const demoOffered = demo?.enabled ?? true;

  return (
    <section className="relative overflow-hidden pt-16">
      {/* WebGL aurora, pinned behind everything and pointer-transparent */}
      <div className="pointer-events-none absolute inset-x-0 top-0 h-[620px] opacity-70">
        <Suspense fallback={null}>
          <Aurora amplitude={1.1} blend={0.6} speed={0.6} />
        </Suspense>
      </div>
      {/* Fade the aurora into the page rather than ending it on a hard edge */}
      <div className="pointer-events-none absolute inset-x-0 top-[420px] h-56 bg-gradient-to-b from-transparent to-ink-950" />

      <div className="relative mx-auto max-w-6xl px-5 pb-20 pt-14 sm:px-8 sm:pt-20">
        <div className="mx-auto max-w-3xl text-center">
          <ServerStatus />

          <h1 className="mt-7 text-balance text-[2.6rem] font-bold leading-[1.05] text-white sm:text-6xl lg:text-7xl">
            Real-time chat and voice,{" "}
            <span className="gradient-text">self-hosted.</span>
          </h1>

          <p className="mx-auto mt-6 max-w-xl text-pretty text-base leading-relaxed text-ink-300 sm:text-lg">
            Rain is a Discord-style platform: direct and group messages, guilds
            with roles, and voice and video calls on a self-hosted SFU. Built
            as a portfolio project to work through realtime architecture end to
            end.
          </p>

          <div className="mt-9 flex animate-fade-up flex-col items-center justify-center gap-3 sm:flex-row">
            <DemoLoginButton variant="primary" size="lg" />
            <Button
              to="/login?mode=signup"
              variant={demoOffered ? "secondary" : "primary"}
              size="lg"
              icon={<FiUserPlus />}
            >
              Create an account
            </Button>
          </div>

          {/* Under the row rather than the button, so the two actions line
              up; and only when there is a demo for it to describe. */}
          <p
            className={`mx-auto mt-3 max-w-sm text-pretty text-xs leading-relaxed text-ink-300 ${
              !demo ? "invisible" : demo.enabled ? "" : "hidden"
            }`}
          >
            The demo is a shared account with a guild and conversations already
            set up. Its messages reset on every sign-in.
          </p>

          <div className="mt-5 flex animate-fade-up flex-wrap items-center justify-center gap-1 delay-70">
            {/* Both leave the app, so they are anchors rather than routes */}
            <Button href={GIT_REPO_URL} variant="ghost" size="sm" icon={<FiGithub />}>
              Source code
            </Button>
            <Button href={API_DOCS_URL} variant="ghost" size="sm" icon={<FiBookOpen />}>
              API docs
            </Button>
            <a
              href="#architecture"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-medium text-ink-300 transition-colors hover:bg-white/[0.06] hover:text-white"
            >
              <FiArrowDown aria-hidden /> How it works
            </a>
          </div>
        </div>

        <div className="mt-12 animate-fade-up delay-140 sm:mt-14">
          <TechStack />
        </div>

        <div className="mt-10 sm:mt-12">
          <ProductShot />
        </div>
      </div>
    </section>
  );
}
