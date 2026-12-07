"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, isRun, type VersionRead, type VersionUnit } from "@/lib/v2/api";
import { explain } from "@/lib/v2/client";
import { useSnapshot } from "@/lib/v2/use-snapshot";
import { extractHeadings, locateFinding, safeDecodeURIComponent, sectionAt, splitAnswers, PIN_REASON, type Location, type ReaderTarget } from "@/lib/v2/reader-core";
import { rememberVersion } from "@/lib/v2/seen-versions";
import { readPrefs, savePrefs, type Prefs, defaultPrefs } from "@/lib/prefs";
import { Drawer } from "@/components/ui/Drawer";
import ExportDialog from "@/components/tasks/ExportDialog";
import KnowledgeMap from "@/components/tasks/KnowledgeMap";
import LearningTools from "./LearningTools";
import SynthesisPanel from "./SynthesisPanel";
import Prose, { type Pin } from "./Prose";
import ReaderChat from "./ReaderChat";

type Finding = { finding_id: string; claim: string; status: string; severity_class: string; location: Location; verification_result?: string; category?: string; context_conflict?: boolean; location_status?: string; evidence?: unknown };
type PinState = { finding: Finding; n: number; ok: boolean; reason?: string; start?: number; end?: number };

const ROLE: Record<string, string> = { tutorial: "教程", exercise: "练习", answer: "参考答案", paper: "试卷", cheatsheet: "速查", chapter: "章节", book_level: "全书层" };
const CHAT_DRAG_CLOSE_THRESHOLD = 88;

function useStablePrefs() {
  const [prefs, setPrefs] = useState<Prefs>(defaultPrefs);
  useEffect(() => {
    const t = setTimeout(() => setPrefs(readPrefs()), 0);
    const sync = () => setPrefs(readPrefs());
    window.addEventListener("aiedu-prefs", sync);
    return () => {
      clearTimeout(t);
      window.removeEventListener("aiedu-prefs", sync);
    };
  }, []);
  return [prefs, (p: Prefs) => { setPrefs(p); savePrefs(p); }] as const;
}

export default function Reader({ taskId }: { taskId: string }) {
  const params = useSearchParams();
  const wantVersion = params.get("version");
  const { snapshot, error: snapError, refresh } = useSnapshot(taskId);
  const run = snapshot && isRun(snapshot) ? snapshot : null;
  const [prefs, setPrefs] = useStablePrefs();

  const versionId = wantVersion ?? run?.version_id ?? null;
  const [read, setRead] = useState<VersionRead | null>(null);
  const [readError, setReadError] = useState("");
  const [loadingVersion, setLoadingVersion] = useState(false);
  const [unitId, setUnitId] = useState<string | null>(() => params.get("unit"));
  const [focus, setFocus] = useState(false);
  const [active, setActive] = useState<string>("");
  const [progress, setProgress] = useState(0);
  const [answersOpen, setAnswersOpen] = useState(false);
  const [drawer, setDrawer] = useState<"toc" | "tech" | null>(null);
  const [chatOpen, setChatOpen] = useState(true);
  // 2026-11-27 手机问答 sheet：ReaderChat 常挂载保留会话历史；仅显隐切换。
  const [chatSheetOpen, setChatSheetOpen] = useState(false);
  const [chatViewport, setChatViewport] = useState<{ width: number; height: number; offsetTop: number; offsetLeft: number } | null>(null);
  // 2026-11-23 平板适配：视口分层（desktop≥1280 / tablet-land 1024-1279 / tablet-port 768-1023 / phone<768）与目录侧栏开合。
  const tier = useViewportTier();
  const [rulerOpen, setRulerOpen] = useState<boolean | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  // 2026-11-22 轮3：文内位置树与 AI 聊天为 VSCode 式 resizable sidebar。
  const [rulerWidth, startRulerResize] = usePanelWidth("aiedu.reader.rulerWidth.v1", 240, 160, 480, 1);
  const [chatWidth, startChatResize] = usePanelWidth("aiedu.reader.chatWidth.v1", 340, 240, 560, -1);
  const [knowledgeOpen, setKnowledgeOpen] = useState(false);
  const [navigationNotice, setNavigationNotice] = useState("");
  const [navigationTick, setNavigationTick] = useState(0);
  const [pins, setPins] = useState<PinState[]>([]);
  const sheetRef = useRef<HTMLDivElement>(null);
  const pendingReaderTarget = useRef<ReaderTarget | null>(null);
  const chatPanelRef = useRef<HTMLDivElement>(null);
  const chatReturnFocusRef = useRef<HTMLElement | null>(null);
  const chatDragRef = useRef<{ pointerId: number; startY: number; moved: boolean } | null>(null);
  const suppressChatHandleClickRef = useRef(false);
  const chatCloseTimerRef = useRef<number | null>(null);
  const chatHistoryMarkerRef = useRef<string | null>(null);

  const closeChatSheet = useCallback(() => {
    const marker = chatHistoryMarkerRef.current;
    chatHistoryMarkerRef.current = null;
    setChatSheetOpen(false);
    // 手机边缘返回会消费问答 sheet 的历史哨兵；主动关闭时一并移除，避免留下空历史。
    if (marker && window.history.state?.__aieduReaderChat === marker) window.history.back();
  }, []);

  const openChatSheet = useCallback(() => {
    if (tier === "phone" && !chatHistoryMarkerRef.current) {
      const marker = crypto.randomUUID();
      window.history.pushState({ ...(window.history.state ?? {}), __aieduReaderChat: marker }, "", window.location.href);
      chatHistoryMarkerRef.current = marker;
    }
    setChatSheetOpen(true);
  }, [tier]);

  // 手机系统返回/侧滑手势优先消费问答 sheet 的哨兵，而不是离开阅读页。
  useEffect(() => {
    if (tier !== "phone") return;
    const onPopState = () => {
      if (!chatHistoryMarkerRef.current) return;
      chatHistoryMarkerRef.current = null;
      setChatSheetOpen(false);
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [tier]);

  // 目录侧栏开合：未设置时按视口默认（桌面展开、平板折叠），设置后按持久化值。
  useEffect(() => {
    const id = requestAnimationFrame(() => {
      let v = matchMedia("(min-width: 1280px)").matches;
      try {
        const stored = localStorage.getItem(RULER_OPEN_KEY);
        if (stored === "1") v = true; else if (stored === "0") v = false;
      } catch { /* 无 localStorage 时按视口默认 */ }
      setRulerOpen(v);
    });
    return () => cancelAnimationFrame(id);
  }, []);
  const rulerShown = rulerOpen ?? true;
  const toggleRuler = useCallback(() => {
    setRulerOpen((open) => {
      const next = !(open ?? true);
      try { localStorage.setItem(RULER_OPEN_KEY, next ? "1" : "0"); } catch { /* 忽略持久化失败 */ }
      return next;
    });
  }, []);

  const artifactId = run?.artifact_id ?? null;

  useEffect(() => {
    if (!artifactId || !versionId) return;
    let alive = true;
    const t = setTimeout(() => {
      setLoadingVersion(true);
      setReadError("");
      api.version(artifactId, versionId)
        .then((v) => {
          if (!alive) return;
          if (v.artifact_id !== artifactId) {
            setReadError("版本读取结果与当前产物不匹配，请重新加载。");
            return;
          }
          setRead(v);
          rememberVersion(artifactId, { version_id: v.version_id, version: v.version, at: Date.now() });
        })
        .catch((e) => alive && setReadError(explain(e)))
        .finally(() => alive && setLoadingVersion(false));
    }, 0);
    return () => { alive = false; clearTimeout(t); };
  }, [artifactId, versionId]);

  const units = useMemo<VersionUnit[]>(() => read?.content.units ?? [], [read]);
  const unit = units.find((u) => u.unit_id === unitId) ?? units[0];
  const split = useMemo(() => (unit ? splitAnswers(unit.body) : { body: "", answers: null }), [unit]);
  const documentAnswers = useMemo(() => {
    const value = read?.document_end_answers;
    return typeof value === "string" && value.trim() ? value : null;
  }, [read]);
  const isLastUnit = Boolean(unit && units.length > 0 && unit.unit_id === units[units.length - 1].unit_id);
  const showDocumentAnswers = documentAnswers !== null && isLastUnit;
  const bodyText = split.body;
  const headings = useMemo(() => extractHeadings(bodyText), [bodyText]);
  const currentSection = useMemo(() => sectionAt(headings, bodyText, active), [headings, bodyText, active]);
  const assetMap = useMemo(() => new Map(
    ((unit as { assets?: { original_ref?: string; blob_hash?: string | null }[] } | undefined)?.assets ?? [])
      .filter((asset): asset is { original_ref: string; blob_hash: string } =>
        Boolean(asset.original_ref && asset.blob_hash))
      .map((asset) => [asset.original_ref, `/api/v2/external-assets/${asset.blob_hash}`]),
  ), [unit]);
  const wikiTargets = useMemo(() => {
    const targets = new Map<string, ReaderTarget>();
    const set = (key: string | undefined, target: ReaderTarget, overwrite = false) => {
      const normalized = key?.trim();
      if (normalized && (overwrite || !targets.has(normalized))) targets.set(normalized, target);
    };
    for (const candidate of units) {
      const base = { unitId: candidate.unit_id };
      set(candidate.unit_id, base);
      set(candidate.title, base);
      const targetHeadings = extractHeadings(splitAnswers(candidate.body).body);
      for (const heading of targetHeadings) {
        const headingTarget: ReaderTarget = { unitId: candidate.unit_id, headingId: heading.id };
        for (const prefix of new Set([candidate.unit_id, candidate.title])) {
          if (!prefix) continue;
          set(`${prefix}#${heading.text}`, headingTarget);
          set(`${prefix}#${heading.id}`, headingTarget);
        }
        if (candidate.unit_id === unit?.unit_id) {
          // Bare heading targets resolve only inside the current unit.
          set(heading.text, headingTarget, true);
          set(heading.id, headingTarget, true);
          set(`#${heading.text}`, headingTarget, true);
          set(`#${heading.id}`, headingTarget, true);
        }
      }
    }
    return targets;
  }, [units, unit]);

  const headingFromLocationHash = useCallback((): string | undefined => {
    const raw = window.location.hash.slice(1);
    if (!raw) return undefined;
    return safeDecodeURIComponent(raw) ?? undefined;
  }, []);

  const writeReaderUnitUrl = useCallback((nextUnitId: string, mode: "push" | "replace", headingId?: string) => {
    const url = new URL(window.location.href);
    url.searchParams.set("unit", nextUnitId);
    url.hash = headingId ? encodeURIComponent(headingId) : "";
    const next = `${url.pathname}${url.search}${url.hash}`;
    window.history[mode === "push" ? "pushState" : "replaceState"](
      { ...(window.history.state ?? {}), __aieduReaderUnit: nextUnitId },
      "",
      next,
    );
  }, []);

  const revealReaderTarget = useCallback((target: ReaderTarget): boolean => {
    if (!target.headingId) {
      window.scrollTo({ top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
      return true;
    }
    const root = sheetRef.current;
    const heading = root
      ? Array.from(root.querySelectorAll<HTMLElement>("h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]")).find((node) => node.id === target.headingId)
      : undefined;
    if (!heading) return false;
    heading.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    return true;
  }, []);

  const navigateToReaderTarget = useCallback((target: ReaderTarget, mode: "push" | "replace" | "none" = "push") => {
    const destination = units.find((candidate) => candidate.unit_id === target.unitId);
    if (!destination) {
      setNavigationNotice(`未找到目标章节“${target.unitId}”，仍停留在当前章节。`);
      return false;
    }
    const resolved: ReaderTarget = target.headingId
      ? { unitId: destination.unit_id, headingId: target.headingId }
      : { unitId: destination.unit_id };
    setNavigationNotice("");
    setAnswersOpen(false);
    setDrawer(null);
    if (destination.unit_id === unit?.unit_id) {
      requestAnimationFrame(() => {
        if (!revealReaderTarget(resolved)) {
          setNavigationNotice(`已定位到“${destination.title || destination.unit_id}”，但未找到目标标题。`);
        }
      });
      if (mode !== "none") writeReaderUnitUrl(destination.unit_id, "replace", resolved.headingId);
      return true;
    }
    pendingReaderTarget.current = resolved;
    setNavigationTick((value) => value + 1);
    setUnitId(destination.unit_id);
    if (mode !== "none") writeReaderUnitUrl(destination.unit_id, mode, resolved.headingId);
    return true;
  }, [revealReaderTarget, unit, units, writeReaderUnitUrl]);

  // 问题定位：版本 + unit hash + span hash 全部通过才渲染；hash 不符的问题不渲染标记。
  const findings = useMemo<Finding[]>(() => (read?.quality.findings as Finding[] | undefined) ?? [], [read]);
  useEffect(() => {
    let alive = true;
    (async () => {
      if (!read || !unit) return setPins([]);
      const mine = findings.filter((f) => f.location?.unit_id === unit.unit_id);
      const out: PinState[] = [];
      for (let i = 0; i < mine.length; i++) {
        const f = mine[i];
        const r = await locateFinding(unit.body, unit.content_hash, read.version_id, f.location);
        out.push(r.ok ? { finding: f, n: i + 1, ok: true, start: r.start, end: r.end } : { finding: f, n: i + 1, ok: false, reason: PIN_REASON[r.reason] });
      }
      if (alive) setPins(out);
    })();
    return () => { alive = false; };
  }, [read, unit, findings]);

  const renderPins = useMemo<Pin[]>(
    () => pins.filter((p) => p.ok && p.start !== undefined && p.end !== undefined && p.start < bodyText.length)
      .map((p) => ({ n: p.n, start: p.start!, end: p.end!, state: p.finding.status === "confirmed" ? "confirmed" as const : "suspected" as const })),
    [pins, bodyText],
  );

  // 首次读取和版本切换后，把实际 unit 写回 URL；无效 unit 明确提示并回退到第一章。
  useEffect(() => {
    if (!read || units.length === 0) return;
    const requested = unitId;
    const fallback = units[0].unit_id;
    const currentParam = new URLSearchParams(window.location.search).get("unit");
    if (requested && units.some((candidate) => candidate.unit_id === requested)) {
      if (currentParam !== requested) {
        writeReaderUnitUrl(requested, "replace", headingFromLocationHash());
      } else {
        const headingId = headingFromLocationHash();
        if (headingId) {
          pendingReaderTarget.current = { unitId: requested, headingId };
          const frame = requestAnimationFrame(() => setNavigationTick((value) => value + 1));
          return () => cancelAnimationFrame(frame);
        }
      }
      return;
    }
    const timer = window.setTimeout(() => {
      setUnitId(fallback);
      writeReaderUnitUrl(fallback, "replace");
      setNavigationNotice(requested ? `未找到目标章节“${requested}”，已显示第一章。` : "");
    }, 0);
    return () => window.clearTimeout(timer);
  }, [headingFromLocationHash, read, unitId, units, writeReaderUnitUrl]);

  // 跨 unit 导航由 Reader 在目标正文提交并完成布局后再定位；Prose 不接触跨 unit DOM。
  useEffect(() => {
    if (!unit) return;
    const target = pendingReaderTarget.current;
    if (!target || target.unitId !== unit.unit_id) return;
    let inner = 0;
    const outer = requestAnimationFrame(() => {
      inner = requestAnimationFrame(() => {
        if (pendingReaderTarget.current !== target) return;
        pendingReaderTarget.current = null;
        if (!revealReaderTarget(target)) {
          setNavigationNotice(`已切换到“${unit.title || unit.unit_id}”，但未找到目标标题。`);
        }
      });
    });
    return () => {
      cancelAnimationFrame(outer);
      if (inner) cancelAnimationFrame(inner);
    };
  }, [navigationTick, revealReaderTarget, unit]);

  // 浏览器前进/后退与 URL 的 unit/hash 保持同一事实源。
  useEffect(() => {
    if (!read || units.length === 0) return;
    const onPopState = () => {
      const requested = new URLSearchParams(window.location.search).get("unit");
      const destination = requested ? units.find((candidate) => candidate.unit_id === requested) : units[0];
      if (!destination) {
        setNavigationNotice(`未找到目标章节“${requested}”，仍停留在当前章节。`);
        return;
      }
      setNavigationNotice("");
      setAnswersOpen(false);
      const headingId = headingFromLocationHash();
      const sameUnit = destination.unit_id === unit?.unit_id;
      setUnitId(destination.unit_id);
      // A chat-sheet history sentinel has the same unit and no heading; it must
      // close the sheet without forcing the article back to the chapter top.
      if (!sameUnit || headingId) {
        setNavigationTick((value) => value + 1);
        pendingReaderTarget.current = headingId
          ? { unitId: destination.unit_id, headingId }
          : { unitId: destination.unit_id };
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [headingFromLocationHash, read, unit, units]);

  // 滚动 → 目录高亮与进度
  useEffect(() => {
    const onScroll = () => {
      const el = document.documentElement;
      const max = el.scrollHeight - el.clientHeight;
      setProgress(max > 0 ? Math.min(100, Math.round((el.scrollTop / max) * 100)) : 0);
      let cur = "";
      for (const h of headings) {
        const node = document.getElementById(h.id);
        if (node && node.getBoundingClientRect().top <= 120) cur = h.id;
      }
      setActive(cur);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [headings, answersOpen]);

  useEffect(() => {
    // 手机问答 sheet 打开时，Escape 只关闭 sheet，不同时退出专注阅读。
    if (!focus || chatSheetOpen) return;
    const k = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || (e as KeyboardEvent & { keyCode?: number }).keyCode === 229) return;
      if (e.key === "Escape") setFocus(false);
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [focus, chatSheetOpen]);

  // 2026-11-27 手机软键盘：把 sheet 固定在 visualViewport 内，而不是把面板向上平移。
  // iOS 的布局视口不一定会随键盘收缩；resize 和 scroll 都要监听，才能覆盖键盘弹出与页面回弹。
  useEffect(() => {
    if (tier !== "phone" || !chatSheetOpen) return;
    const vv = window.visualViewport;
    let frame = 0;
    const update = () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        setChatViewport({
          width: Math.max(1, Math.round(vv?.width ?? window.innerWidth)),
          height: Math.max(1, Math.round(vv?.height ?? window.innerHeight)),
          offsetTop: Math.max(0, Math.round(vv?.offsetTop ?? 0)),
          offsetLeft: Math.max(0, Math.round(vv?.offsetLeft ?? 0)),
        });
      });
    };
    update();
    vv?.addEventListener("resize", update);
    vv?.addEventListener("scroll", update);
    window.addEventListener("resize", update);
    return () => {
      cancelAnimationFrame(frame);
      vv?.removeEventListener("resize", update);
      vv?.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
      setChatViewport(null);
    };
  }, [tier, chatSheetOpen]);

  // 2026-11-27 真机反馈 T3：选中正文拉起问答框（用户复核：拉起太敏感）。
  // 改为「选中稳定 500ms 后 + 至少 2 个非空白字符」才拉起，拖选过程不弹。
  useEffect(() => {
    if (tier !== "phone") return;
    let timer: number | undefined;
    const capture = () => {
      window.clearTimeout(timer);
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) return;
      const node = sel.getRangeAt(0).commonAncestorContainer;
      const el = node.nodeType === Node.TEXT_NODE ? node.parentElement : (node as Element);
      const prose = el?.closest(".prose");
      // 只把教程正文中的选字当作引用；聊天回答也使用 Prose，不能反过来触发教程引用或拉起问答。
      if (!prose?.closest(".sheet-wrap") || prose.closest(".chat-messages")) return;
      if (sel.toString().trim().length < 2) return;
      timer = window.setTimeout(() => openChatSheet(), 500);
    };
    document.addEventListener("selectionchange", capture);
    return () => {
      document.removeEventListener("selectionchange", capture);
      window.clearTimeout(timer);
    };
  }, [tier, openChatSheet]);

  // 2026-11-27 手机问答 sheet：焦点留在 dialog 内、不自动拉起软键盘，关闭后归还触发点。
  useEffect(() => {
    if (tier !== "phone" || !chatSheetOpen) return;
    const prev = document.body.style.overflow;
    if (!chatReturnFocusRef.current && document.activeElement instanceof HTMLElement) {
      chatReturnFocusRef.current = document.activeElement;
    }
    document.body.style.overflow = "hidden";
    const k = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || (e as KeyboardEvent & { keyCode?: number }).keyCode === 229) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeChatSheet();
        return;
      }
      if (e.key !== "Tab") return;
      const panel = chatPanelRef.current;
      if (!panel) return;
      const focusables = Array.from(panel.querySelectorAll<HTMLElement>(
        'button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), a[href], summary, [tabindex]:not([tabindex="-1"])'
      )).filter((node) => node.getClientRects().length > 0);
      if (focusables.length === 0) {
        e.preventDefault();
        panel.focus({ preventScroll: true });
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const focused = document.activeElement;
      if (e.shiftKey && (focused === panel || focused === first || !(focused instanceof Node) || !panel.contains(focused))) {
        e.preventDefault();
        last.focus({ preventScroll: true });
      } else if (!e.shiftKey && (focused === panel || focused === last)) {
        e.preventDefault();
        first.focus({ preventScroll: true });
      }
    };
    window.addEventListener("keydown", k);
    const focusFrame = requestAnimationFrame(() => chatPanelRef.current?.focus({ preventScroll: true }));
    return () => {
      cancelAnimationFrame(focusFrame);
      document.body.style.overflow = prev;
      window.removeEventListener("keydown", k);
      const target = chatReturnFocusRef.current;
      requestAnimationFrame(() => {
        if (target?.isConnected) target.focus({ preventScroll: true });
      });
    };
  }, [tier, chatSheetOpen, closeChatSheet]);

  // Shift+F7 已改由 Shell 折叠最左侧应用导航；Shift+F6 仍折叠 AI 聊天。
  useEffect(() => {
    const toggleChat = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.ctrlKey || event.metaKey || event.altKey || !event.shiftKey) return;
      if (event.key === "F6") {
        event.preventDefault(); setChatOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", toggleChat);
    return () => window.removeEventListener("keydown", toggleChat);
  }, []);

  useEffect(() => () => {
    if (chatCloseTimerRef.current !== null) window.clearTimeout(chatCloseTimerRef.current);
  }, []);

  useEffect(() => {
    if (!chatSheetOpen) return;
    if (chatCloseTimerRef.current !== null) {
      window.clearTimeout(chatCloseTimerRef.current);
      chatCloseTimerRef.current = null;
    }
    suppressChatHandleClickRef.current = false;
    const panel = chatPanelRef.current;
    panel?.style.removeProperty("--chat-drag-y");
    panel?.removeAttribute("data-dragging");
  }, [chatSheetOpen]);

  const setChatPanelDragOffset = (offset: number | null) => {
    const panel = chatPanelRef.current;
    if (!panel) return;
    if (offset === null) {
      panel.style.removeProperty("--chat-drag-y");
      return;
    }
    panel.style.setProperty("--chat-drag-y", `${Math.round(offset * 10) / 10}px`);
  };

  const onChatHandlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !event.isPrimary) return;
    event.preventDefault();
    chatDragRef.current = { pointerId: event.pointerId, startY: event.clientY, moved: false };
    suppressChatHandleClickRef.current = false;
    setChatPanelDragOffset(0);
    chatPanelRef.current?.setAttribute("data-dragging", "true");
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* 合成事件或旧浏览器不支持捕获 */ }
  };

  const onChatHandlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = chatDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const dy = event.clientY - drag.startY;
    if (Math.abs(dy) > 4) drag.moved = true;
    const panelHeight = chatPanelRef.current?.getBoundingClientRect().height ?? 720;
    const maxOffset = Math.max(72, panelHeight * 0.64);
    // 只让把手捕获指针；向下阻尼跟随，向上留少量回弹余量，内容区仍保持独立滚动。
    const resisted = dy >= 0 ? Math.min(maxOffset, dy * 0.82) : Math.max(-18, dy * 0.16);
    setChatPanelDragOffset(resisted);
  };

  const endChatHandleDrag = (event: React.PointerEvent<HTMLDivElement>, cancelled = false) => {
    const drag = chatDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const dy = event.clientY - drag.startY;
    chatDragRef.current = null;
    try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* 指针已释放 */ }
    const panel = chatPanelRef.current;
    panel?.removeAttribute("data-dragging");
    if (drag.moved) suppressChatHandleClickRef.current = true;

    if (!cancelled && dy >= CHAT_DRAG_CLOSE_THRESHOLD) {
      const panelHeight = panel?.getBoundingClientRect().height ?? 720;
      setChatPanelDragOffset(panelHeight + 32);
      chatCloseTimerRef.current = window.setTimeout(() => {
        chatCloseTimerRef.current = null;
        closeChatSheet();
      }, 170);
      return;
    }
    setChatPanelDragOffset(0);
  };

  const onChatHandleClick = () => {
    if (suppressChatHandleClickRef.current) {
      suppressChatHandleClickRef.current = false;
      return;
    }
    closeChatSheet();
  };

  const gotoPin = useCallback((n: number) => {
    document.querySelectorAll(".is-active").forEach((e) => e.classList.remove("is-active"));
    const el = document.querySelector<HTMLElement>(`[data-pin="${n}"], [data-pin-block="${n}"]`);
    el?.classList.add("is-active");
    el?.scrollIntoView({ block: "center", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }, []);

  const isCurrent = read?.export_binding?.is_current ?? (!run?.version_id || read?.version_id === run.version_id);

  if (!run && !snapError) return <div className="skeleton" style={{ height: 480 }} aria-busy="true" aria-label="正在加载" />;
  if (!run) return <div className="empty"><p>{snapError || "无法读取任务。"}</p><Link className="btn" href={`/tasks/${taskId}`}>回到工作台</Link></div>;
  if (!versionId) {
    return (
      <div className="empty"><h1 className="title">尚无已保存产物</h1><p>写好第一个单元后就可以阅读。</p><Link className="btn" href={`/tasks/${taskId}`}>回到工作台</Link></div>
    );
  }

  const versionLabel = read ? `v${read.version}` : "…";
  const serif = prefs.serif;
  const stale = pins.filter((p) => !p.ok);
  const title = (run.resolved_task as { title?: string } | undefined)?.title ?? "阅读";

  // 平板/桌面列宽：桌面用可持久化宽度，平板用固定窄列；竖屏不提供停靠目录（改用抽屉）。
  const rulerDocked = !focus && rulerShown && (tier === "desktop" || tier === "tablet-land");
  const rulerDockedWidth = rulerWidth;
  const chatWidthEffective = tier === "tablet-port" ? Math.min(Math.max(chatWidth, 240), 320) : chatWidth;
  // 软键盘打开后 visualViewport 可能只剩 300–480px；此时让会话/辅助信息退让，优先保留消息与输入。
  const chatCompact = chatViewport !== null && chatViewport.height < 480;
  const chatModalOpen = tier === "phone" && chatSheetOpen;
  const gridColumns = focus || tier === "phone"
    ? "minmax(0, 1fr)"
    : `${rulerDocked ? `${rulerDockedWidth}px ` : ""}minmax(0, 1fr)${chatOpen ? ` ${chatWidthEffective}px` : ""}`;

  const ruler = (
    <nav aria-label="目录">
      <h2>文内位置</h2>
      {headings.length === 0 ? <p className="hint">这份内容没有标题。</p> : (
        <div className="ruler-track">
          {headings.map((h) => {
            const hasIssue = false;
            return (
              <a key={h.id} href={`#${h.id}`} className={`tick l${Math.min(h.level, 3)}`} aria-current={active === h.id ? "true" : undefined}
                onClick={() => setDrawer(null)}>
                {h.text}{hasIssue && <span className="tick-issue" aria-hidden="true">◇</span>}
              </a>
            );
          })}
        </div>
      )}
      {units.length > 1 && (
        <div style={{ marginTop: 20 }}>
          <h2>章节</h2>
          <ul>
            {units.map((u) => (
              <li key={u.unit_id}>
                <button className="btn btn-quiet btn-sm" style={{ width: "100%", justifyContent: "flex-start" }} aria-pressed={u.unit_id === unit?.unit_id}
                  onClick={() => { setUnitId(u.unit_id); setAnswersOpen(false); setDrawer(null); window.scrollTo({ top: 0 }); }}>
                  {u.unit_id === unit?.unit_id ? "● " : "○ "}{u.title || ROLE[u.artifact_role] || u.artifact_role}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {tier === "phone" && (
        <div className="reader-phone-tools" role="group" aria-label="阅读工具">
          <button className="btn btn-sm" onClick={() => setPrefs({ ...prefs, size: Math.max(14, prefs.size - 1) })} aria-label="减小字号">A−</button>
          <button className="btn btn-sm" onClick={() => setPrefs({ ...prefs, size: Math.min(22, prefs.size + 1) })} aria-label="增大字号">A+</button>
          <button className="btn btn-sm" aria-pressed={focus} onClick={() => setFocus(!focus)}>{focus ? "退出专注" : "专注"}</button>
          <button className="btn btn-primary btn-sm" title={read && !read.export_binding ? "当前版本缺少固定导出绑定，暂不能下载" : undefined} onClick={() => { setDrawer(null); setExportOpen(true); }} disabled={!read?.export_binding}>下载 {versionLabel}</button>
        </div>
      )}
      <p className="hint" style={{ marginTop: 16 }}>已读到 {progress}%</p>
    </nav>
  );

  return (
    <div className="reader-shell">
      <div className="progress-line" style={{ width: `${progress}%` }} aria-hidden="true" />
      <div className="reader-top" inert={chatModalOpen || undefined}>
        {tier === "phone" ? (
          // 2026-11-27 移动端阅读优先：手机专属顶栏（返回 + 单元标题 + 目录/问答），工具收进目录 sheet。
          <>
            <Link className="reader-back" href={`/tasks/${taskId}`} aria-label="返回任务页">‹</Link>
            <div className="reader-phone-title">{unit?.title ?? title}</div>
            <div className="reader-phone-actions">
              <button className="btn btn-sm" aria-pressed={drawer === "toc"} onClick={() => setDrawer(drawer === "toc" ? null : "toc")}>目录</button>
              <button className="btn btn-sm" aria-pressed={chatSheetOpen} onClick={(event) => {
                chatReturnFocusRef.current = event.currentTarget;
                if (chatSheetOpen) closeChatSheet(); else openChatSheet();
              }}>问答</button>
            </div>
          </>
        ) : (
          <>
            <nav className="crumbs grow" aria-label="位置" style={{ margin: 0 }}>
              <Link href="/">任务</Link><span aria-hidden="true">/</span>
              <Link href={`/tasks/${taskId}`}>{title}</Link><span aria-hidden="true">/</span>
              <span aria-current="page">阅读</span>
            </nav>
            <div className="reader-tools" role="group" aria-label="阅读设置">
              <button className="btn btn-sm" aria-pressed={tier === "tablet-port" ? drawer === "toc" : rulerShown}
                title={tier === "tablet-port" ? "打开目录" : rulerShown ? "折叠目录" : "展开目录"}
                onClick={() => { if (tier === "tablet-port") setDrawer(drawer === "toc" ? null : "toc"); else toggleRuler(); }}>目录</button>
              <button className="btn btn-sm" onClick={() => setPrefs({ ...prefs, size: Math.max(14, prefs.size - 1) })} aria-label="减小字号">A−</button>
              <button className="btn btn-sm" onClick={() => setPrefs({ ...prefs, size: Math.min(22, prefs.size + 1) })} aria-label="增大字号">A+</button>
              <button className="btn btn-sm" aria-pressed={focus} onClick={() => setFocus(!focus)}>{focus ? "退出专注" : "专注"}</button>
              <button className="btn btn-sm chat-toggle-btn" aria-keyshortcuts="Shift+F6" onClick={() => setChatOpen(!chatOpen)} title={chatOpen ? "折叠聊天（Shift + F6）" : "展开聊天（Shift + F6）"}>{chatOpen ? "折叠聊天" : "展开聊天"}</button>
              <button className="btn btn-primary btn-sm" title={read && !read.export_binding ? "当前版本缺少固定导出绑定，暂不能下载" : undefined} onClick={() => setExportOpen(true)} disabled={!read?.export_binding}>下载 {versionLabel}</button>
            </div>
          </>
        )}
      </div>

      {readError && <div className="banner banner-danger" role="alert" style={{ marginBottom: 12 }}><div>{readError}</div></div>}
      {!isCurrent && read && (
        <div className="banner banner-warn banner-historic" role="status">
          <div><b>只读 · 历史版本。</b> 你正在看 v{read.version}，当前版本更新。历史版本只能下载草稿，最终交付请切换到当前版本。 <Link href={`/tasks/${taskId}/read`}>回到当前版本</Link></div>
        </div>
      )}
      {run.stop_reason === "external_import_no_model_calls" ? <p style={{ marginBottom: 12 }}><span className="demo-tag">外部导入</span> <span className="muted">原文已按固定版本保存；本次仅做规则解析，未调用模型。</span></p> : run.demo && <p style={{ marginBottom: 12 }}><span className="demo-tag">演示</span> <span className="muted">内容由演示模式生成，不是真实模型输出。</span></p>}

      <details className="reader-knowledge disclosure" style={{ marginBottom: 20 }} onToggle={(e) => setKnowledgeOpen(e.currentTarget.open)} inert={chatModalOpen || undefined}>
        <summary>探索知识体系与方法卡</summary>
        {knowledgeOpen && <KnowledgeMap taskId={taskId} versionId={versionId} onNavigate={navigateToReaderTarget} />}
        {knowledgeOpen && read && <LearningTools key={read.version_id} taskId={taskId} read={read} onNavigate={navigateToReaderTarget} />}
        {knowledgeOpen && read && <SynthesisPanel key={`${read.version_id}:${read.quality_hash}`} taskId={taskId} run={run} read={read} onNavigate={navigateToReaderTarget} />}
      </details>
      <div className={`reader-grid${focus ? " focus" : ""}`} style={{ gridTemplateColumns: gridColumns }} inert={chatModalOpen || undefined}>
        {rulerDocked && (
          <aside className="ruler" aria-label="目录与章节" style={{ width: rulerDockedWidth }}>
            {ruler}
            <ResizeHandle side="right" label="拖拽调整文内位置面板宽度" onPointerDown={startRulerResize} />
          </aside>
        )}

        <article className={`sheet-wrap${serif ? " serif" : ""}`}>
          {loadingVersion && !read ? (
            <div className="sheet" aria-busy="true"><div className="skeleton" style={{ height: 36, width: "60%" }} /><div className="skeleton" style={{ height: 14, marginTop: 24 }} /><div className="skeleton" style={{ height: 14, marginTop: 10 }} /><div className="skeleton" style={{ height: 14, marginTop: 10, width: "80%" }} /></div>
          ) : (
            <div className={`sheet${isCurrent ? "" : " historic"}`} ref={sheetRef}>
              <header className="sheet-head">
                <span>{title}</span>
                <span>固定版本 {versionLabel}{read && (read.quality.tqi_verdict ? "" : "")}</span>
              </header>
              {navigationNotice && <div className="banner banner-warn reader-target-notice" role="alert">{navigationNotice}</div>}
              {units.length === 0 && read && <p className="muted">这个版本没有可显示的内容。</p>}
              {unit ? (
                <>
                  <Prose key={`${unit.unit_id}-${read?.version_id}`} source={bodyText} headings={headings} wikiTargets={wikiTargets} assets={assetMap} pins={renderPins} onPinClick={gotoPin} onWikiNavigate={navigateToReaderTarget} />
                  {split.answers && (
                    <div className="answer-gate">
                      <button className="answer-toggle" aria-expanded={answersOpen} aria-controls="answers" onClick={() => setAnswersOpen(!answersOpen)}>
                        <span>{answersOpen ? "收起参考答案" : "显示参考答案"}</span><span aria-hidden="true">{answersOpen ? "▲" : "▼"}</span>
                      </button>
                      <div id="answers" hidden={!answersOpen}>{answersOpen && <Prose source={split.answers} />}</div>
                    </div>
                  )}
                  {showDocumentAnswers && <DocumentAnswersGate source={documentAnswers!} />}
                </>
              ) : null}
              <footer className="sheet-foot">
                <span>已读到 {progress}%</span>
                <button className="btn btn-quiet btn-sm" onClick={() => setDrawer("tech")}>技术信息</button>
              </footer>
            </div>
          )}
          {stale.length > 0 && <p className="hint" style={{ marginTop: 8 }}>有 {stale.length} 个问题的位置已过期，没有标在正文里。</p>}
        </article>

        {tier !== "phone" && chatOpen && !focus && (
          <div className="chat-cell" style={{ width: chatWidthEffective }}>
            <ReaderChat taskId={taskId} read={read} currentUnitId={unit?.unit_id ?? null} currentSection={currentSection} open={chatOpen} onOpenChange={setChatOpen} width={chatWidth} />
            <ResizeHandle side="left" label="拖拽调整 AI 聊天面板宽度" onPointerDown={startChatResize} />
          </div>
        )}
        {tier !== "phone" && !chatOpen && !focus && (
          <button className="chat-expand-tab" onClick={() => setChatOpen(true)} aria-label="展开 AI 聊天（Shift+F6）" title="展开 AI 聊天（Shift + F6）">‹</button>
        )}
      </div>

      {/* 2026-11-27 手机问答 sheet：ReaderChat 常挂载保留会话；sheet 边界跟随 visualViewport。 */}
      {tier === "phone" && (
        <div
          className={`chat-sheet${chatSheetOpen ? " open" : ""}`}
          aria-hidden={!chatSheetOpen}
          style={chatViewport ? {
            top: chatViewport.offsetTop,
            left: chatViewport.offsetLeft,
            width: chatViewport.width,
            height: chatViewport.height,
            right: "auto",
            bottom: "auto",
          } : undefined}
        >
          <div className="scrim" onClick={closeChatSheet} aria-hidden="true" />
          <div ref={chatPanelRef} className={`chat-sheet-panel${chatCompact ? " chat-sheet-compact" : ""}`} role="dialog" aria-modal="true" aria-label="AI 聊天" tabIndex={-1}>
            <div className="drawer-grab" role="button" tabIndex={0} aria-label="收起问答面板，向下拖动可关闭"
              onPointerDown={onChatHandlePointerDown}
              onPointerMove={onChatHandlePointerMove}
              onPointerUp={(event) => endChatHandleDrag(event)}
              onPointerCancel={(event) => endChatHandleDrag(event, true)}
              onClick={onChatHandleClick}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  closeChatSheet();
                }
              }}><span aria-hidden="true" /></div>
            <ReaderChat taskId={taskId} read={read} currentUnitId={unit?.unit_id ?? null} currentSection={currentSection} open={chatSheetOpen} onOpenChange={(v) => { if (!v) closeChatSheet(); }} width={400} sessionsCollapsed={true} />
          </div>
        </div>
      )}
      <Drawer open={drawer === "toc"} onClose={() => setDrawer(null)} title="目录" side="bottom" sheetHeights>{ruler}</Drawer>
      <Drawer open={drawer === "tech"} onClose={() => setDrawer(null)} title="技术信息" side="right">
        {read && (
          <dl className="kv" style={{ gridTemplateColumns: "auto 1fr" }}>
            <dt>版本编号</dt><dd className="mono" style={{ textAlign: "left" }}>{read.version_id}</dd>
            <dt>正文校验值</dt><dd className="mono" style={{ textAlign: "left" }}>{read.content_hash}</dd>
            <dt>质量校验值</dt><dd className="mono" style={{ textAlign: "left" }}>{read.quality_hash}</dd>
            <dt>单元校验值</dt><dd className="mono" style={{ textAlign: "left" }}>{unit?.content_hash}</dd>
          </dl>
        )}
      </Drawer>

      {read?.export_binding && (
        <ExportDialog key={`${read.artifact_id}:${read.version_id}`} open={exportOpen} onClose={() => setExportOpen(false)} binding={read.export_binding} versionLabel={versionLabel} title={title} deliveryDecision={run.delivery_decision} refresh={refresh} />
      )}
    </div>
  );
}


// 2026-11-23 平板适配：视口分层与目录侧栏开合持久化。
type ViewportTier = "desktop" | "tablet-land" | "tablet-port" | "phone";
const RULER_OPEN_KEY = "aiedu.reader.rulerOpen.v1";

function useViewportTier(): ViewportTier {
  const [tier, setTier] = useState<ViewportTier>("desktop");
  useEffect(() => {
    const queries: Array<[ViewportTier, MediaQueryList]> = [
      ["desktop", matchMedia("(min-width: 1280px)")],
      ["tablet-land", matchMedia("(min-width: 1024px) and (max-width: 1279px)")],
      ["tablet-port", matchMedia("(min-width: 768px) and (max-width: 1023px)")],
      ["phone", matchMedia("(max-width: 767px)")],
    ];
    const update = () => setTier(queries.find(([, m]) => m.matches)?.[0] ?? "desktop");
    update();
    queries.forEach(([, m]) => m.addEventListener("change", update));
    return () => queries.forEach(([, m]) => m.removeEventListener("change", update));
  }, []);
  return tier;
}

// VSCode 式 resizable sidebar：面板边缘拖拽调宽，min/max 限界，宽度持久到 localStorage。
function usePanelWidth(key: string, initial: number, min: number, max: number, grow: 1 | -1): [number, (e: React.PointerEvent<HTMLDivElement>) => void] {
  const [width, setWidth] = useState(initial);
  const latest = useRef(initial);
  useEffect(() => {
    // 水合后异步读取持久宽度，避免 effect 内同步 setState（react-hooks/set-state-in-effect）。
    const id = requestAnimationFrame(() => {
      try {
        const v = Number(localStorage.getItem(key));
        if (Number.isFinite(v) && v >= min && v <= max) { setWidth(v); latest.current = v; }
      } catch { /* 无 localStorage 时使用默认宽度 */ }
    });
    return () => cancelAnimationFrame(id);
  }, [key, min, max]);
  const start = useCallback((e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const startX = e.clientX;
    const startW = latest.current;
    const move = (ev: PointerEvent) => {
      const next = Math.min(max, Math.max(min, Math.round(startW + grow * (ev.clientX - startX))));
      latest.current = next;
      setWidth(next);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      try { localStorage.setItem(key, String(latest.current)); } catch { /* 忽略持久化失败 */ }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  }, [key, min, max, grow]);
  return [width, start];
}

function ResizeHandle({ side, label, onPointerDown }: { side: "left" | "right"; label: string; onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => void }) {
  return <div className={`panel-resize ${side}`} role="separator" aria-orientation="vertical" aria-label={label} onPointerDown={onPointerDown} />;
}

function DocumentAnswersGate({ source }: { source: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="answer-gate">
      <button className="answer-toggle" aria-expanded={open} aria-controls="document-answers" onClick={() => setOpen(!open)}>
        <span>{open ? "收起统一参考答案" : "显示统一参考答案"}</span><span aria-hidden="true">{open ? "▲" : "▼"}</span>
      </button>
      <div id="document-answers" hidden={!open}>{open && <Prose source={source} />}</div>
    </div>
  );
}




