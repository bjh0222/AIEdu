import { describe, expect, it } from "vitest";
import { decideBackAction, topOpenLayer, type BackDecisionState } from "./back-stack";

const root: BackDecisionState = {
  externalLink: false,
  pendingRemove: false,
  importMenuOpen: false,
  activeMaterial: false,
  exportOpen: false,
  syncOpen: false,
  settingsOpen: false,
  diagnosticOpen: false,
  readerLayerOpen: false,
  readerScreen: false,
  librarySearchFocused: false,
  librarySearch: "",
};

describe("back stack", () => {
  it("closes an open sheet before leaving the reader", () => {
    expect(topOpenLayer(new Set(["toc"]))).toBe("toc");
    expect(topOpenLayer(new Set(["search", "settings"]))).toBe("search");
    expect(topOpenLayer(new Set())).toBeNull();
  });

  it.each([
    [{ externalLink: true }, "close-external-link"],
    [{ pendingRemove: true }, "close-remove"],
    [{ importMenuOpen: true }, "close-import-menu"],
    [{ activeMaterial: true }, "close-material"],
    [{ exportOpen: true }, "close-export"],
    [{ syncOpen: true }, "close-sync"],
    [{ settingsOpen: true }, "close-settings"],
    [{ diagnosticOpen: true }, "close-diagnostic"],
    [{ readerScreen: true, readerLayerOpen: true }, "close-reader-layer"],
    [{ readerScreen: true }, "navigate-library"],
    [{ librarySearchFocused: true }, "dismiss-search-focus"],
    [{ librarySearch: "浮力" }, "clear-search"],
    [{}, "exit"],
  ] as const)("decides %o as %s", (patch, expected) => {
    expect(decideBackAction({ ...root, ...patch })).toBe(expected);
  });

  it("does not let modal close fall through to app exit", () => {
    expect(decideBackAction({ ...root, pendingRemove: true, librarySearchFocused: true })).toBe("close-remove");
    expect(decideBackAction({ ...root, externalLink: true, librarySearch: "浮力" })).toBe("close-external-link");
  });
});
