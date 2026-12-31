/**
 * A real screenshot of the demo account. Regenerate it with
 * `node frontend/scripts/capture-screenshots.mjs` when the UI changes; the sizes
 * here must match that script's viewports (at 2x).
 */
export default function ProductShot() {
  return (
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
          alt="Rain: a server's channels, a conversation and its members (a direct message on small screens)"
          className="block h-auto w-full"
          loading="lazy"
          decoding="async"
        />
      </picture>
    </div>
  );
}
