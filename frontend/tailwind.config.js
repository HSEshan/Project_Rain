/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      // Named by job, not by hue. Every value is defined once, here.
      colors: {
        // Surfaces, darkest first. A step up in surface or a hairline border
        // separates things; shadows are only for what floats over the page.
        canvas: "#08090a",
        surface: "#0f1011",
        raised: "#161718",
        // Hairlines. `line` is also the hover and selected fill.
        line: "#23252a",
        "line-strong": "#383b3f",
        // Text under white, brightest first. `muted` is the dimmest allowed:
        // at least 4.5:1 on canvas, surface and raised. On `line` use `fog`.
        mist: "#d0d6e0",
        fog: "#9aa0aa",
        muted: "#858a94",
        // Rain cyan: the logo and the one main action of a view. Nothing else.
        accent: { DEFAULT: "#22d3ee", hover: "#67e8f9" },
        // States. Never colour alone: a ring, an icon or a word goes with it.
        // Unread is white.
        live: "#4cc38a", // connected, in a call, speaking, being called
        danger: "#ff8383", // failed, muted, leaving, deleting
        warn: "#e8b04b", // reconnecting
      },
      // A bare `border` is a hairline, not Tailwind's light grey
      borderColor: { DEFAULT: "#23252a" },
      fontFamily: {
        sans: [
          "Inter Rain", "Inter", "ui-sans-serif", "system-ui", "-apple-system",
          "Segoe UI", "Roboto", "Helvetica Neue", "Arial", "sans-serif",
        ],
        mono: [
          "ui-monospace", "SFMono-Regular", "Menlo", "Consolas",
          "Liberation Mono", "monospace",
        ],
      },
      // Nothing in the app is heavier than 590
      fontWeight: { medium: "510", semibold: "590" },
      // With `rounded-full`, the whole set of radii
      borderRadius: { control: "6px", card: "12px" },
      boxShadow: {
        // For what floats over the page: dialogs, menus, tooltips
        lift: "0 16px 40px -16px rgba(0,0,0,0.8)",
      },
      keyframes: {
        "fade-up": {
          from: { opacity: "0", transform: "translateY(8px)" },
          to: { opacity: "1", transform: "translateY(0)" },
        },
        "fade-in": { from: { opacity: "0" }, to: { opacity: "1" } },
        "scale-in": {
          from: { opacity: "0", transform: "translateY(4px) scale(0.985)" },
          to: { opacity: "1", transform: "translateY(0) scale(1)" },
        },
      },
      animation: {
        "fade-up": "fade-up 0.3s cubic-bezier(0.16,1,0.3,1) both",
        "fade-in": "fade-in 0.2s ease-out both",
        "scale-in": "scale-in 0.15s cubic-bezier(0.16,1,0.3,1) both",
      },
    },
  },
  plugins: [require("tailwind-scrollbar")],
};
