import { FiArrowDown, FiGithub, FiUserPlus } from "react-icons/fi";
import { Button } from "../shared/Button";
import DemoLoginButton from "../demo/DemoLoginButton";
import { useDemoStatus } from "../demo/useDemoStatus";
import { GIT_REPO_URL } from "../shared/links";
import ProductShot from "./ProductShot";
import ServerStatus from "./ServerStatus";
import TechStack from "./TechStack";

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
    <section className="pt-16">
      <div className="mx-auto max-w-6xl px-5 pb-20 pt-14 sm:px-8 sm:pt-20">
        <div className="max-w-3xl">
          <ServerStatus />

          <h1 className="mt-7 text-balance text-[2.6rem] font-medium leading-[1.05] tracking-[-0.022em] text-white sm:text-6xl lg:text-[64px]">
            Real-time chat and voice, self-hosted.
          </h1>

          <p className="mt-6 max-w-xl text-pretty text-base leading-relaxed text-fog sm:text-lg">
            Rain is a Discord-style platform: direct and group messages, guilds
            with roles, and voice and video calls on a self-hosted SFU. Built
            as a portfolio project to work through realtime architecture end to
            end.
          </p>

          <div className="mt-9 flex flex-col gap-3 sm:flex-row sm:items-center">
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
            className={`mt-3 max-w-sm text-pretty text-xs leading-relaxed text-fog ${
              !demo ? "invisible" : demo.enabled ? "" : "hidden"
            }`}
          >
            The demo is a shared account with a guild and conversations already
            set up. Its messages reset on every sign-in.
          </p>

          <div className="-ml-3 mt-5 flex flex-wrap items-center gap-1">
            <Button href={GIT_REPO_URL} variant="ghost" size="sm" icon={<FiGithub />}>
              Source code
            </Button>
            <a
              href="#architecture"
              className="inline-flex h-8 items-center gap-1.5 rounded-control px-3 text-xs font-medium text-fog transition-colors hover:bg-raised hover:text-white"
            >
              <FiArrowDown aria-hidden /> How it works
            </a>
          </div>
        </div>

        <div className="mt-12 sm:mt-14">
          <TechStack />
        </div>

        <div className="mt-10 sm:mt-12">
          <ProductShot />
        </div>
      </div>
    </section>
  );
}
