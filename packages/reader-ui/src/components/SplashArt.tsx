import styles from "./SplashArt.module.css";

export type SplashVariant = "sky" | "green" | "distance";

const skyPortrait = new URL("../assets/splash/sky.webp", import.meta.url).href;
const skyLandscape = new URL("../assets/splash/sky.webp", import.meta.url).href;
const greenPortrait = new URL("../assets/splash/green.webp", import.meta.url).href;
const greenLandscape = new URL("../assets/splash/green.webp", import.meta.url).href;
const distancePortrait = new URL("../assets/splash/distance-mobile.webp", import.meta.url).href;
const distanceLandscape = new URL("../assets/splash/distance.webp", import.meta.url).href;

const ART_SOURCES: Record<SplashVariant, { landscape: string; portrait: string }> = {
  sky: { landscape: skyLandscape, portrait: skyPortrait },
  green: { landscape: greenLandscape, portrait: greenPortrait },
  distance: { landscape: distanceLandscape, portrait: distancePortrait },
};

export function SplashArt({ variant }: { variant: SplashVariant | null }) {
  if (variant === null) return null;
  const sources = ART_SOURCES[variant];
  return (
    <div className={styles.canvas} data-variant={variant}>
      <picture className={styles.picture}>
        <source media="(orientation: portrait) and (max-width: 767px)" srcSet={sources.portrait} />
        <img
          className={styles.image}
          src={sources.landscape}
          alt=""
          sizes="100vw"
          loading="eager"
          decoding="async"
          draggable={false}
        />
      </picture>
      <div className={styles.haze} aria-hidden="true" />
    </div>
  );
}
