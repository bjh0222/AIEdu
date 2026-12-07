import { StrictMode } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SplashScreen, validateBundledSplashFont } from "../components/SplashScreen";

let failLoad = false;
let fontLoadGate: Promise<void> | null = null;
const fontSet = {
  add: vi.fn(),
  check: vi.fn(() => true),
  load: vi.fn(async () => {
    if (failLoad) throw new Error("font failed");
    if (fontLoadGate) await fontLoadGate;
    return [];
  }),
};

class FontFaceMock {
  status = "loaded";
  display = "block";
  style = "normal";
  weight = "400";
  constructor(public family: string, public source: string) {}
  async load() {
    if (failLoad) throw new Error("font failed");
    return this;
  }
}

Object.defineProperty(window, "FontFace", { configurable: true, writable: true, value: FontFaceMock });
Object.defineProperty(document, "fonts", { configurable: true, value: fontSet });

function splashSection() {
  return document.querySelector('section[aria-label="AI Edu 开屏"]');
}

describe("SplashScreen", () => {
  beforeEach(() => {
    failLoad = false;
    fontLoadGate = null;
    fontSet.add.mockClear();
    fontSet.check.mockClear();
    fontSet.load.mockClear();
  });

  it("uses the original AI Edu splash and plays once per session", async () => {
    const key = `splash-${crypto.randomUUID()}`;
    expect(await validateBundledSplashFont()).toBe(true);
    expect(fontSet.load).toHaveBeenCalled();
    expect(fontSet.check).toHaveBeenCalled();
    const onFinish = vi.fn();
    const first = render(<SplashScreen sessionKey={key} durationMs={20} onFinish={onFinish} />);
    const skip = await screen.findByRole("button", { name: "跳过开屏" });
    expect(splashSection()).toBeInTheDocument();
    expect(first.container.querySelector("img[width='84'][height='84']")).toBeInTheDocument();
    await act(async () => {
      await new Promise((resolve) => window.setTimeout(resolve, 420));
    });
    fireEvent.click(skip);
    await waitFor(() => expect(onFinish).toHaveBeenCalledOnce());
    expect(sessionStorage.getItem(key)).toBe("1");
    first.unmount();

    const secondFinish = vi.fn();
    render(<SplashScreen sessionKey={key} durationMs={20} onFinish={secondFinish} />);
    await waitFor(() => expect(secondFinish).toHaveBeenCalledOnce());
    expect(screen.queryByRole("button", { name: "跳过开屏" })).not.toBeInTheDocument();
  });

  it("still plays once under React StrictMode", async () => {
    const key = `splash-strict-${crypto.randomUUID()}`;
    render(<StrictMode><SplashScreen sessionKey={key} durationMs={20} /></StrictMode>);
    expect(await screen.findByRole("button", { name: "跳过开屏" })).toBeInTheDocument();
  });

  it("waits for the host to become ready before deciding to play", async () => {
    const key = `splash-gated-${crypto.randomUUID()}`;
    const view = render(<SplashScreen enabled={false} sessionKey={key} durationMs={20} />);
    expect(screen.queryByRole("button", { name: "跳过开屏" })).not.toBeInTheDocument();
    view.rerender(<SplashScreen enabled sessionKey={key} durationMs={20} />);
    expect(await screen.findByRole("button", { name: "跳过开屏" })).toBeInTheDocument();
    expect(splashSection()).toBeInTheDocument();
  });

  it("covers the ready host immediately while the bundled font is loading", async () => {
    const key = `splash-cover-${crypto.randomUUID()}`;
    let releaseFont!: () => void;
    fontLoadGate = new Promise<void>((resolve) => { releaseFont = resolve; });
    const view = render(<SplashScreen enabled={false} sessionKey={key} durationMs={20} />);
    expect(splashSection()).toBeNull();

    view.rerender(<SplashScreen enabled sessionKey={key} durationMs={20} />);

    expect(splashSection()).toHaveAttribute("data-phase", "pending");
    expect(splashSection()).toHaveAttribute("data-font-ready", "false");
    expect(screen.queryByRole("button", { name: "跳过开屏" })).not.toBeInTheDocument();
    expect(view.container.querySelector("img[width='84'][height='84']")).not.toBeInTheDocument();
    expect(screen.queryByText("愿你有天蓝可往")).not.toBeInTheDocument();

    await act(async () => {
      releaseFont();
      await fontLoadGate;
    });

    expect(await screen.findByRole("button", { name: "跳过开屏" })).toBeInTheDocument();
    expect(splashSection()).toHaveAttribute("data-font-ready", "true");
    expect(view.container.querySelector("img[width='84'][height='84']")).toBeInTheDocument();
  });

  it("skips the splash entirely when font validation fails", async () => {
    failLoad = true;
    const key = `splash-fail-${crypto.randomUUID()}`;
    const onFinish = vi.fn();
    render(<SplashScreen sessionKey={key} durationMs={20} onFinish={onFinish} />);
    await waitFor(() => expect(onFinish).toHaveBeenCalledOnce());
    expect(splashSection()).toBeNull();
  });
});
