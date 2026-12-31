import { FiArrowDown, FiArrowRight } from "react-icons/fi";
import TechStack from "./TechStack";

/** One message's way through the system. */
const STEPS = [
  { title: "You", detail: "press send" },
  { title: "Gateway", detail: "receives it" },
  { title: "Postgres", detail: "saves it" },
  { title: "Redis", detail: "passes it on" },
  { title: "Everyone", detail: "sees it" },
];

/** Measured results only. */
const RESULTS = [
  { figure: "72 ms", label: "for a message to arrive, usually, on the live site" },
  { figure: "3.3 million", label: "deliveries in a 57-hour test with 250 simulated people, none missing" },
  { figure: "2,000", label: "people online at once in a load test" },
];

export default function HowItWorks() {
  return (
    <section id="how-it-works" className="border-y border-line bg-surface py-24">
      <div className="mx-auto max-w-6xl px-5 sm:px-8">
        <h2 className="text-balance text-3xl font-medium text-white sm:text-[40px] sm:leading-tight">
          How a message travels
        </h2>

        <ol className="mt-10 flex flex-col gap-2 lg:flex-row lg:items-center">
          {STEPS.map((step, i) => (
            <li key={step.title} className="flex flex-col items-center gap-2 lg:flex-1 lg:flex-row">
              <div className="w-full rounded-card border border-line bg-canvas px-5 py-4 text-center lg:flex-1">
                <span className="block text-[15px] font-semibold text-white">{step.title}</span>
                <span className="mt-0.5 block text-[13px] text-fog">{step.detail}</span>
              </div>
              {i < STEPS.length - 1 && (
                <>
                  <FiArrowRight className="hidden shrink-0 text-muted lg:block" size={16} aria-hidden />
                  <FiArrowDown className="shrink-0 text-muted lg:hidden" size={16} aria-hidden />
                </>
              )}
            </li>
          ))}
        </ol>

        <dl className="mt-14 grid gap-x-12 gap-y-8 sm:grid-cols-3">
          {RESULTS.map((result) => (
            <div key={result.figure} className="flex flex-col-reverse justify-end">
              <dt className="mt-1 text-pretty text-sm leading-relaxed text-fog">{result.label}</dt>
              <dd className="text-3xl font-medium text-white">{result.figure}</dd>
            </div>
          ))}
        </dl>

        <div className="mt-14">
          <TechStack />
        </div>
      </div>
    </section>
  );
}
