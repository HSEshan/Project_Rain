/**
 * The product, as a real screenshot of the demo account. It replaced a mock-up
 * built in markup, whose invented channels and messages were never the app.
 * Regenerate with `node frontend/scripts/capture-screenshots.mjs` when the UI
 * changes; the sizes here must match that script's viewports (at 2x).
 */
export default function ProductShot() {
  return (
    <figure>
      <div className="overflow-hidden rounded-card border border-line bg-surface">
        <picture>
          <source
            media="(max-width: 639px)"
            srcSet="/landing/app-mobile.webp"
            width={780}
            height={1560}
          />
          <img
            src="/landing/app-desktop.webp"
            width={2560}
            height={1600}
            alt="Screenshot of Rain signed in to the demo account: a guild's channels, a conversation and its members (a direct message on small screens)"
            className="block h-auto w-full"
            loading="lazy"
            decoding="async"
          />
        </picture>
      </div>
      <figcaption className="mt-3 text-xs text-fog">
        A screenshot of the demo account, not a mock-up.
      </figcaption>
    </figure>
  );
}
