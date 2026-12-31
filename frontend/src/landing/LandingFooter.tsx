import { FiGithub, FiUserPlus } from "react-icons/fi";
import DemoLoginButton from "../demo/DemoLoginButton";
import { Button } from "../shared/Button";
import { GIT_REPO_URL } from "../shared/links";
import Logo from "./Logo";

export default function LandingFooter() {
  return (
    <>
      <section className="px-5 py-24 sm:px-8">
        <div className="mx-auto max-w-2xl text-center">
          <h2 className="text-balance text-3xl font-medium text-white sm:text-5xl">
            Make a room. Say something.
          </h2>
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
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 sm:px-8">
          <Logo size={22} />
          <Button href={GIT_REPO_URL} variant="ghost" size="sm" icon={<FiGithub />}>
            Source code
          </Button>
        </div>
      </footer>
    </>
  );
}
