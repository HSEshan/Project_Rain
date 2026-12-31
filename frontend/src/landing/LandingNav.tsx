import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { FiMenu, FiX } from "react-icons/fi";
import { Button } from "../shared/Button";
import DemoLoginButton from "../demo/DemoLoginButton";
import Logo from "./Logo";

const LINKS = [
  { href: "#features", label: "Features" },
  { href: "#how-it-works", label: "How it works" },
  // Served beside the app, not by its router: an ordinary link
  { href: "/blog/", label: "Blog" },
];

export default function LandingNav() {
  const [scrolled, setScrolled] = useState(false);
  const [open, setOpen] = useState(false);

  // No edge at the top of the page, one once there is something under the bar
  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  return (
    <header
      className={`fixed inset-x-0 top-0 z-50 border-b bg-canvas transition-colors ${
        scrolled ? "border-line" : "border-transparent"
      }`}
    >
      <nav className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5 sm:px-8">
        <Link to="/" aria-label="Rain home">
          <Logo />
        </Link>

        <div className="hidden items-center gap-1 md:flex">
          {LINKS.map((link) => (
            <a
              key={link.href}
              href={link.href}
              className="inline-flex h-10 items-center rounded-control px-3.5 text-sm text-mist transition-colors hover:bg-raised hover:text-white"
            >
              {link.label}
            </a>
          ))}
        </div>

        <div className="hidden items-center gap-2 md:flex">
          {/* One way in for people with an account. The demo is the hero's
              main action, so the bar does not repeat it. */}
          <Button to="/login" variant="secondary" size="sm">
            Sign in
          </Button>
        </div>

        <button
          className="rounded-control p-2 text-mist transition-colors hover:bg-raised md:hidden"
          onClick={() => setOpen((v) => !v)}
          aria-label={open ? "Close menu" : "Open menu"}
          aria-expanded={open}
        >
          {open ? <FiX size={20} /> : <FiMenu size={20} />}
        </button>
      </nav>

      {open && (
        <div className="border-t border-line bg-canvas px-5 pb-5 pt-2 md:hidden">
          {LINKS.map((link) => (
            <a
              key={link.href}
              href={link.href}
              onClick={() => setOpen(false)}
              className="block rounded-control px-2 py-3 text-sm text-mist hover:bg-raised"
            >
              {link.label}
            </a>
          ))}
          <div className="mt-3 space-y-2">
            <DemoLoginButton variant="primary" size="md" full />
            <Button to="/login" variant="secondary" full>
              Sign in
            </Button>
          </div>
        </div>
      )}
    </header>
  );
}
