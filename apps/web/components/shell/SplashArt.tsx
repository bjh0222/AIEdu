"use client";

import { getImageProps } from "next/image";
import styles from "./SplashArt.module.css";
import type { Variant } from "./Splash";

const ART_SOURCES: Record<Variant, { landscape: string; portrait: string }> = {
  sky: { landscape: "/splash/sky.webp", portrait: "/splash/sky.webp" },
  green: { landscape: "/splash/green.webp", portrait: "/splash/green.webp" },
  distance: { landscape: "/splash/distance.webp", portrait: "/splash/distance-mobile.webp" },
};

const IMAGE_COMMON = {
  alt: "",
  fill: true,
  sizes: "100vw",
  unoptimized: true,
  priority: true,
} as const;

export default function SplashArt({ variant }: { variant: Variant | null }) {
  if (variant === null) return null;

  const sources = ART_SOURCES[variant];
  const { props: { src: portraitSrc } } = getImageProps({ ...IMAGE_COMMON, src: sources.portrait });
  const { props: imageProps } = getImageProps({ ...IMAGE_COMMON, src: sources.landscape });

  return (
    <div className={styles.canvas} data-variant={variant}>
      <picture className={styles.picture}>
        <source media="(orientation: portrait) and (max-width: 767px)" srcSet={portraitSrc} />
        <img {...imageProps} className={styles.image} alt="" />
      </picture>
      <div className={styles.haze} aria-hidden="true" />
    </div>
  );
}
