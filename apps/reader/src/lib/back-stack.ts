export type BackLayer = "toc" | "search" | "bookmarks" | "settings" | "diagnostic" | "reader";

export function topOpenLayer(layers: ReadonlySet<BackLayer>): BackLayer | null {
  for (const layer of ["toc", "search", "bookmarks", "settings", "diagnostic"] as const) {
    if (layers.has(layer)) return layer;
  }
  return null;
}
