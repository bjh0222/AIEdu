import { useCallback, useEffect, useRef, useState, type AnimationEvent as ReactAnimationEvent, type CSSProperties } from "react";
import { SplashArt, type SplashVariant } from "./SplashArt";
import styles from "./Splash.module.css";

const PLAYED_KEY = "aiedu.splash.played.v1";
const INDEX_KEY = "aiedu.splash.index.v1";
const VARIANTS: SplashVariant[] = ["sky", "green", "distance"];
const COPY_LINES: Record<SplashVariant, string[]> = {
  sky: ["愿你有天蓝可往", "有皓白可依"],
  green: ["愿你踏遍山川", "愿你满怀青绿"],
  distance: ["愿你始终自由", "始终美好", "始终奔赴热爱"],
};
const FONT_FAMILY = '"AI Edu HuaWenXingKai"';
const FONT_LOAD_SPEC = `400 32px ${FONT_FAMILY}`;
const FONT_TEXT = Array.from(new Set([...Object.values(COPY_LINES).flat().join(""), "AI Edu", "跳过开屏"])).join("");
const FONT_LOAD_TIMEOUT_MS = 4_000;
const LOGO_URL = new URL("../assets/splash/ai-edu-mark.svg", import.meta.url).href;
const memoryPlayed = new Set<string>();

export interface SplashScreenProps {
  enabled?: boolean;
  sessionKey?: string;
  durationMs?: number;
  onFinish?: () => void;
  className?: string;
}

function readPlayedMark(key: string): boolean {
  if (memoryPlayed.has(key)) return true;
  try { return sessionStorage.getItem(key) === "1"; } catch { return false; }
}

function writePlayedMark(key: string) {
  memoryPlayed.add(key);
  try { sessionStorage.setItem(key, "1"); } catch { /* page-memory fallback */ }
}

function readRotationIndex(): number | null {
  const sources: Storage[] = [];
  try { sources.push(localStorage); } catch { /* unavailable */ }
  try { sources.push(sessionStorage); } catch { /* unavailable */ }
  for (const storage of sources) {
    try {
      const value = Number(storage.getItem(INDEX_KEY));
      if (Number.isInteger(value) && value >= 0 && value < VARIANTS.length) return value;
    } catch { /* try next */ }
  }
  return null;
}

function writeRotationIndex(index: number) {
  try { localStorage.setItem(INDEX_KEY, String(index)); return; } catch { /* fallback */ }
  try { sessionStorage.setItem(INDEX_KEY, String(index)); } catch { /* no persistence */ }
}

async function loadSplashFont(): Promise<boolean> {
  if (typeof document === "undefined" || !document.fonts) return false;
  return new Promise((resolve) => {
    let settled = false;
    let timer = 0;
    const finish = (ready: boolean) => {
      if (settled) return;
      settled = true;
      window.clearTimeout(timer);
      resolve(ready);
    };
    timer = window.setTimeout(() => finish(false), FONT_LOAD_TIMEOUT_MS);
    document.fonts.load(FONT_LOAD_SPEC, FONT_TEXT)
      .then(() => finish(document.fonts.check(FONT_LOAD_SPEC, FONT_TEXT)))
      .catch(() => finish(false));
  });
}

export async function validateBundledSplashFont(): Promise<boolean> {
  return loadSplashFont();
}

function WrittenCharacters({ text, offset = 0, horizontal = false }: { text: string; offset?: number; horizontal?: boolean }) {
  return Array.from(text).map((char, index) => (
    <span
      key={`${char}-${index}`}
      className={styles.inkChar}
      data-writing={horizontal ? "horizontal" : "vertical"}
      style={{ animationDelay: `${(horizontal ? 820 : 110) + (offset + index) * (horizontal ? 42 : 55)}ms` } as CSSProperties}
    >
      {char === " " ? "\u00a0" : char}
    </span>
  ));
}

type Phase = "pending" | "loading" | "playing" | "closing" | "done";

export function SplashScreen({
  enabled = true,
  sessionKey = PLAYED_KEY,
  durationMs = 2600,
  onFinish,
  className = "",
}: SplashScreenProps) {
  const [phase, setPhase] = useState<Phase>("pending");
  const [variant, setVariant] = useState<SplashVariant | null>(null);
  const closeTimerRef = useRef<number | null>(null);
  const closeAtRef = useRef(0);
  const startedAtRef = useRef(0);
  const finishRef = useRef(false);
  const finish = useCallback(() => {
    if (finishRef.current) return;
    finishRef.current = true;
    onFinish?.();
  }, [onFinish]);
  const close = useCallback(() => setPhase((current) => current === "playing" ? "closing" : current), []);
  const skip = useCallback(() => {
    if (phase !== "playing" || Date.now() - startedAtRef.current < 400) return;
    close();
  }, [close, phase]);

  useEffect(() => {
    if (!enabled) return;
    if (readPlayedMark(sessionKey)) {
      setPhase("done");
      return;
    }
    let cancelled = false;
    let onVisible: () => void = () => undefined;
    async function start() {
      if (cancelled || readPlayedMark(sessionKey)) return;
      setPhase("loading");
      writePlayedMark(sessionKey);
      const currentIndex = readRotationIndex();
      const nextIndex = currentIndex === null ? 0 : (currentIndex + 1) % VARIANTS.length;
      setVariant(VARIANTS[nextIndex]);
      const fontReady = await loadSplashFont();
      if (cancelled) return;
      if (!fontReady) {
        setPhase("done");
        return;
      }
      startedAtRef.current = Date.now();
      setPhase("playing");
      writeRotationIndex(nextIndex);
    }
    const frame = requestAnimationFrame(() => {
      if (cancelled) return;
      if (document.visibilityState === "visible") {
        void start();
        return;
      }
      onVisible = () => {
        if (document.visibilityState === "visible") void start();
      };
      document.addEventListener("visibilitychange", onVisible, { once: true });
    });
    return () => {
      cancelled = true;
      cancelAnimationFrame(frame);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [enabled, sessionKey]);

  useEffect(() => {
    if (phase !== "playing") return;
    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const delay = reduceMotion ? Math.min(900, durationMs) : durationMs;
    closeAtRef.current = Date.now() + delay;
    closeTimerRef.current = window.setTimeout(close, delay);
    return () => {
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    };
  }, [close, durationMs, phase]);

  useEffect(() => {
    if (phase === "closing") {
      const timer = window.setTimeout(() => setPhase("done"), 300);
      return () => window.clearTimeout(timer);
    }
    if (phase === "done") finish();
    return undefined;
  }, [finish, phase]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState !== "visible" || phase !== "playing") return;
      const remaining = Math.max(0, closeAtRef.current - Date.now());
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = window.setTimeout(close, remaining);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" && event.key !== "Enter") return;
      if (phase !== "playing" || Date.now() - startedAtRef.current < 400) return;
      close();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [close, phase]);

  const onAnimationEnd = useCallback((event: ReactAnimationEvent<HTMLElement>) => {
    if (phase === "closing" && event.animationName.includes("splashExit")) setPhase("done");
  }, [phase]);

  if (!enabled || phase === "done" || (phase === "pending" && readPlayedMark(sessionKey))) return null;
  const fontReady = phase === "playing" || phase === "closing";
  return (
    <section
      className={`aiedu-reader ${styles.splash} ${phase === "closing" ? styles.closing : ""} ${className}`.trim()}
      onAnimationEnd={onAnimationEnd}
      data-phase={phase}
      data-variant={variant}
      data-font-ready={fontReady ? "true" : "false"}
      aria-label="AI Edu 开屏"
      role="presentation"
    >
      {phase === "playing" && <button type="button" className={styles.skip} onClick={skip}>跳过开屏</button>}
      <div className={styles.scene} aria-hidden="true"><SplashArt variant={variant} /></div>
      {fontReady && variant !== null && (
        <p className={styles.copy}>
          {COPY_LINES[variant].map((line, lineIndex) => (
            <span key={line} className={styles.copyLine}>
              <WrittenCharacters text={line} offset={lineIndex * 8} />
            </span>
          ))}
        </p>
      )}
      {fontReady && variant !== null && (
        <div className={styles.brand}>
          <img className={styles.logo} src={LOGO_URL} alt="" width={84} height={84} draggable={false} />
          <span className={styles.brandName} aria-label="AI Edu">
            <WrittenCharacters text="AI Edu" horizontal />
          </span>
        </div>
      )}
    </section>
  );
}
