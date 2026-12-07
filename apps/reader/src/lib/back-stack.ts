export type BackLayer = "toc" | "search" | "bookmarks" | "settings" | "diagnostic" | "reader";

export type BackDecisionState = {
  externalLink: boolean;
  pendingRemove: boolean;
  importMenuOpen: boolean;
  activeMaterial: boolean;
  exportOpen: boolean;
  syncOpen: boolean;
  settingsOpen: boolean;
  diagnosticOpen: boolean;
  readerLayerOpen: boolean;
  readerScreen: boolean;
  librarySearchFocused: boolean;
  librarySearch: string;
};

export type BackAction =
  | "close-external-link"
  | "close-remove"
  | "close-import-menu"
  | "close-material"
  | "close-export"
  | "close-sync"
  | "close-settings"
  | "close-diagnostic"
  | "close-reader-layer"
  | "navigate-library"
  | "dismiss-search-focus"
  | "clear-search"
  | "exit";

export function decideBackAction(state: BackDecisionState): BackAction {
  if (state.externalLink) return "close-external-link";
  if (state.pendingRemove) return "close-remove";
  if (state.importMenuOpen) return "close-import-menu";
  if (state.activeMaterial) return "close-material";
  if (state.exportOpen) return "close-export";
  if (state.syncOpen) return "close-sync";
  if (state.settingsOpen) return "close-settings";
  if (state.diagnosticOpen) return "close-diagnostic";
  if (state.readerScreen && state.readerLayerOpen) return "close-reader-layer";
  if (state.readerScreen) return "navigate-library";
  if (state.librarySearchFocused) return "dismiss-search-focus";
  if (state.librarySearch.trim()) return "clear-search";
  return "exit";
}

export function topOpenLayer(layers: ReadonlySet<BackLayer>): BackLayer | null {
  for (const layer of ["toc", "search", "bookmarks", "settings", "diagnostic"] as const) {
    if (layers.has(layer)) return layer;
  }
  return null;
}
