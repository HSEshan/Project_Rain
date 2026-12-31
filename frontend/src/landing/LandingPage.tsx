import Features from "./Features";
import Hero from "./Hero";
import HowItWorks from "./HowItWorks";
import LandingFooter from "./LandingFooter";
import LandingNav from "./LandingNav";

export default function LandingPage() {
  return (
    <div className="min-h-screen overflow-x-hidden bg-canvas">
      <LandingNav />
      <main>
        <Hero />
        <Features />
        <HowItWorks />
        <LandingFooter />
      </main>
    </div>
  );
}
