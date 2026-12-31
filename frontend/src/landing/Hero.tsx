import { FiGithub, FiUserPlus } from "react-icons/fi";
import { Button } from "../shared/Button";
import DemoLoginButton from "../demo/DemoLoginButton";
import { useDemoStatus } from "../demo/useDemoStatus";
import { GIT_REPO_URL } from "../shared/links";
import ProductShot from "./ProductShot";
import ServerStatus from "./ServerStatus";

/**
 * For anyone, engineer or not: what it is, one click to try it, and what it
 * looks like. The headline is not animated in, because a fade delays the moment
 * the browser counts the largest thing on the page as painted.
 */
export default function Hero() {
  const demo = useDemoStatus();
  // Without a demo on this server, signing up is the main action
  const demoOffered = demo?.enabled ?? true;

  return (
    <section className="pt-16">
      <div className="mx-auto max-w-6xl px-5 pb-20 pt-14 sm:px-8 sm:pt-20">
        <div className="mx-auto flex max-w-3xl flex-col items-center text-center">
          <ServerStatus />

          <h1 className="text-balance text-[2.6rem] font-medium leading-[1.05] tracking-[-0.022em] text-white sm:text-6xl lg:text-[64px]">
            Chat and calls, in real time.
          </h1>

          <p className="mt-6 max-w-lg text-pretty text-base leading-relaxed text-fog sm:text-lg">
            Message friends, start a server, hop into a call.
            {demoOffered && " Try the demo, no account needed."}
          </p>

          <div className="mt-9 flex w-full flex-col justify-center gap-3 sm:flex-row sm:items-center">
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

          <div className="mt-4">
            <Button href={GIT_REPO_URL} variant="ghost" size="sm" icon={<FiGithub />}>
              Source code
            </Button>
          </div>
        </div>

        <div className="mt-12 sm:mt-14">
          <ProductShot />
        </div>
      </div>
    </section>
  );
}
