"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { VersionRead } from "@/lib/v2/api";
import Prose from "@/components/reader/Prose";
import { clearPending, explain, getReceipt, newKey, pendingActions, sha256Hex } from "@/lib/v2/client";
import {
  chatResultFromResponse,
  readerChatPendingKey,
  sendReaderChat,
  type ChatContextUnit,
  type ChatMessageView,
  type ChatQuoteBinding,
  type ChatScope,
} from "@/lib/v2/chat-api";
import type { SectionSlice } from "@/lib/v2/reader-core";

type ChatSession = {
  id: string;
  title: string;
  messages: ChatMessageView[];
};

const SCOPE_LABEL: Record<ChatScope, string> = {
  current_quote: "当前引用",
  current_section: "当前节",
  current_chapter: "当前章",
};

const UNRESOLVED_CHAT_PREFIX = "aiedu.readerChat.unresolved.";

function preserveUnresolvedChat(taskId: string, key: string) {
  try {
    sessionStorage.setItem(`${UNRESOLVED_CHAT_PREFIX}${key}`, JSON.stringify({ task_id: taskId, key, at: Date.now() }));
  } catch {
    /* 存储不可用时不阻断用户继续使用；界面仍会显示未确认提示。 */
  }
}

export default function ReaderChat({ taskId, read, currentUnitId, currentSection, open, onOpenChange, width = 400, sessionsCollapsed = false }: {
  taskId: string;
  currentUnitId: string | null;
  currentSection: SectionSlice | null;
  read: VersionRead | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  width?: number;
  /** 手机档：会话列表折叠为 details，节省纵向空间（2026-11-27）。 */
  sessionsCollapsed?: boolean;
}) {
  const [sessions, setSessions] = useState<ChatSession[]>(() => [{
    id: "chat-1",
    title: "新会话",
    messages: [],
  }]);
  const [activeId, setActiveId] = useState("chat-1");
  const [scope, setScope] = useState<ChatScope>("current_section");
  const [question, setQuestion] = useState("");
  const [quote, setQuote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [receiptBusy, setReceiptBusy] = useState(false);
  const [pendingReceipt, setPendingReceipt] = useState<{ key: string; sessionId: string } | null>(null);
  const [canDismissPending, setCanDismissPending] = useState(false);
  const [unknownNotice, setUnknownNotice] = useState("");
  const messagesRef = useRef<HTMLDivElement>(null);
  const messagesContentRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const followLatestRef = useRef(true);
  const composingRef = useRef(false);
  const compositionEndedAtRef = useRef(Number.NEGATIVE_INFINITY);

  const units = useMemo(() => read?.content.units ?? [], [read]);
  const currentUnit = units.find((u) => u.unit_id === currentUnitId) ?? units[0];
  const chatIdentityReady = Boolean(read?.artifact_id && read.version_id && read.content_hash && currentUnit?.unit_id && currentUnit.content_hash);
  const active = sessions.find((s) => s.id === activeId) ?? sessions[0];
  const fallbackScope: ChatScope = currentSection ? "current_section" : "current_chapter";
  const previousUnitIdRef = useRef(currentUnitId);

  useEffect(() => {
    // sessionStorage is browser-only; restore on the next frame to avoid a
    // server/client hydration mismatch and to remain compatible with the
    // repository's react-hooks/set-state-in-effect rule.
    const frame = window.requestAnimationFrame(() => {
      const pending = pendingActions()
        .filter((item) => item.action_kind === "reader_chat" && item.task_id === taskId)
        .sort((a, b) => a.at - b.at);
      const latest = pending[pending.length - 1];
      if (latest) {
        setPendingReceipt({ key: latest.key, sessionId: "chat-1" });
        setCanDismissPending(false);
      }
    });
    return () => window.cancelAnimationFrame(frame);
  }, [taskId]);

  useEffect(() => {
    if (previousUnitIdRef.current === currentUnitId) return;
    previousUnitIdRef.current = currentUnitId;
    setQuote("");
    setScope(fallbackScope);
    setError("");
  }, [currentUnitId, fallbackScope]);

  useEffect(() => {
    const capture = () => {
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed || selection.rangeCount === 0) return;
      const range = selection.getRangeAt(0);
      const node = range.commonAncestorContainer;
      const element = node.nodeType === Node.TEXT_NODE ? node.parentElement : node as Element;
      const prose = element?.closest(".prose");
      // 聊天回答和知识卡同样使用 Prose；只有教程正文中的选字应成为答疑引用。
      if (!prose?.closest(".sheet-wrap") || prose.closest(".chat-messages")) return;
      const text = selection.toString().replace(/\r\n/g, "\n").trim();
      if (text) {
        setQuote(text.slice(0, 4000));
        setError("");
      }
    };
    document.addEventListener("selectionchange", capture);
    return () => document.removeEventListener("selectionchange", capture);
  }, []);


  const scrollToLatest = useCallback((behavior: ScrollBehavior = "auto") => {
    followLatestRef.current = true;
    requestAnimationFrame(() => {
      const node = messagesRef.current;
      if (node) node.scrollTo({ top: node.scrollHeight, behavior });
    });
  }, []);

  const resizeInput = useCallback(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(120, Math.max(58, node.scrollHeight))}px`;
  }, []);

  useEffect(() => {
    resizeInput();
  }, [question, open, resizeInput]);

  useEffect(() => {
    if (!open) return;
    const vv = window.visualViewport;
    window.addEventListener("resize", resizeInput);
    vv?.addEventListener("resize", resizeInput);
    return () => {
      window.removeEventListener("resize", resizeInput);
      vv?.removeEventListener("resize", resizeInput);
    };
  }, [open, resizeInput]);

  useEffect(() => {
    if (open) scrollToLatest();
  }, [activeId, active?.messages.length, busy, open, scrollToLatest]);

  // Markdown / KaTeX / 图片会继续撑高内容；输入框、范围选择和会话列表也会压缩消息区。
  // 用户仍在底部时始终贴合最新回答；向上阅读旧消息后暂停自动跟随。
  useEffect(() => {
    if (!open) return;
    const content = messagesContentRef.current;
    const viewport = messagesRef.current;
    if (!content || !viewport || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (followLatestRef.current) scrollToLatest();
    });
    observer.observe(content);
    observer.observe(viewport);
    return () => observer.disconnect();
  }, [activeId, open, scrollToLatest]);


  function addMessage(sessionId: string, message: ChatMessageView) {
    setSessions((items) => {
      const next = items.map((s) => {
        if (s.id !== sessionId) return s;
        const title = s.title === "新会话" && message.role === "user" ? message.content.slice(0, 24) : s.title;
        return { ...s, title, messages: [...s.messages, message] };
      });
      return next;
    });
  }

  function removeMessage(sessionId: string, messageId: string) {
    setSessions((items) => items.map((session) => session.id === sessionId
      ? { ...session, messages: session.messages.filter((message) => message.id !== messageId) }
      : session));
  }

  function clearQuote() {
    setQuote("");
    if (scope === "current_quote") setScope(fallbackScope);
  }

  function chooseScope(next: ChatScope) {
    setError("");
    setScope(next);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const prompt = question.trim();
    const sentScope = scope;
    const sentQuote = quote.trim();
    if (!prompt || busy || pendingReceipt || !active) return;
    if (!read?.artifact_id || !read.version_id || !read.content_hash || !currentUnit?.unit_id || !currentUnit.content_hash) {
      setError("当前版本缺少完整的产物、版本或正文身份，暂不能发送问题。");
      return;
    }
    if (sentScope === "current_quote" && !sentQuote) {
      setError("请先在正文中选择要提问的文字。");
      return;
    }
    if (sentScope === "current_section" && !currentSection) {
      setError("当前内容没有可识别的节，请切换到当前章。");
      return;
    }
    if (sentScope === "current_quote" && !currentUnit) {
      setError("当前版本没有可读取的章节。");
      return;
    }
    if (sentQuote && sentScope === "current_section" && currentSection && !currentSection.body.includes(sentQuote)) {
      setError("选中的文字不在当前节内，请改选本节文字，或切换到当前章/当前引用。");
      return;
    }
    let contextUnits: ChatContextUnit[] = [];
    if (sentScope === "current_section" && currentSection) {
      const body = currentSection.body;
      contextUnits = [{
        unit_id: currentUnit.unit_id,
        title: [currentUnit.title, currentSection.title].filter(Boolean).join(" / "),
        body,
        unit_hash: currentUnit.content_hash,
        body_hash: await sha256Hex(body),
      }];
    } else if (sentScope === "current_chapter") {
      const body = currentUnit.body;
      contextUnits = [{
        unit_id: currentUnit.unit_id,
        title: currentUnit.title ?? "",
        body,
        unit_hash: currentUnit.content_hash,
        body_hash: await sha256Hex(body),
      }];
    }
    const quoteBinding: ChatQuoteBinding | null = sentQuote ? {
      unit_id: currentUnit.unit_id,
      unit_hash: currentUnit.content_hash,
      quote_hash: await sha256Hex(sentQuote),
    } : null;

    const sessionId = active.id;
    const requestKey = newKey();
    const userMessageId = crypto.randomUUID();
    followLatestRef.current = true;
    // 手机发送后收起软键盘，给回答留出可视高度；桌面端保留输入焦点，便于连续追问。
    if (sessionsCollapsed) textareaRef.current?.blur();
    addMessage(sessionId, { id: userMessageId, role: "user", content: prompt, quote: sentQuote || undefined, scope: sentScope });
    setQuestion("");
    setQuote("");
    // 节/章是用户的明确选择，发送后继续保留；只有“仅引用”需要回到可独立提问的背景范围。
    setScope(sentScope === "current_quote" ? fallbackScope : sentScope);
    setBusy(true);
    setError("");
    try {
      const result = await sendReaderChat({
        task_id: taskId,
        artifact_id: read.artifact_id,
        version_id: read.version_id,
        content_hash: read.content_hash,
        question: prompt,
        scope: sentScope,
        context_units: contextUnits,
        selected_quote: sentQuote || null,
        quote_binding: quoteBinding,
      }, { key: requestKey });
      addMessage(sessionId, { id: result.assistant.id, role: "assistant", content: result.assistant.content });
    } catch (err) {
      const pendingKey = readerChatPendingKey(err);
      if (pendingKey) {
        setPendingReceipt({ key: pendingKey, sessionId });
        setCanDismissPending(false);
        setError(explain(err));
      } else {
        // A known failure produced no answer and no receipt. Remove the
        // optimistic bubble and restore the exact question/selection so the
        // retry is one clean request rather than a duplicate.
        removeMessage(sessionId, userMessageId);
        setQuestion(prompt);
        setQuote(sentQuote);
        setScope(sentScope);
        setError(err instanceof Error ? err.message : "聊天请求失败。");
      }
    } finally {
      setBusy(false);
    }
  }

  async function queryChatReceipt() {
    if (!pendingReceipt || receiptBusy) return;
    setReceiptBusy(true);
    setCanDismissPending(false);
    setError("");
    try {
      const receipt = await getReceipt(pendingReceipt.key);
      if (receipt.status === "completed") {
        const result = chatResultFromResponse(receipt.response);
        addMessage(pendingReceipt.sessionId, { id: result.assistant.id, role: "assistant", content: result.assistant.content });
        clearPending(pendingReceipt.key);
        setPendingReceipt(null);
        setCanDismissPending(false);
      } else if (receipt.status === "failed") {
        clearPending(pendingReceipt.key);
        setPendingReceipt(null);
        setCanDismissPending(false);
        const detail = receipt.error && typeof receipt.error === "object" && "message" in receipt.error
          ? (receipt.error as { message?: unknown }).message
          : null;
        setError(typeof detail === "string" && detail ? detail : "聊天请求已明确失败。");
      } else if (receipt.status === "running") {
        setError("聊天请求仍在处理中，请稍后再次查询。");
      } else {
        setCanDismissPending(true);
        setError("尚未查到已完成回执，仍不能断定请求未执行。可停止等待并继续；重新提问可能产生第二次模型调用。");
      }
    } catch (err) {
      setCanDismissPending(false);
      setError(`回执查询失败：${explain(err)}`);
    } finally {
      setReceiptBusy(false);
    }
  }

  function dismissPendingReceipt() {
    if (!pendingReceipt) return;
    preserveUnresolvedChat(taskId, pendingReceipt.key);
    clearPending(pendingReceipt.key);
    setUnknownNotice(`上一条请求仍未确认，回执 ${pendingReceipt.key.slice(0, 8)} 已保留。重新提问可能产生第二次模型调用。`);
    setPendingReceipt(null);
    setCanDismissPending(false);
    setError("");
  }

  function newSession() {
    const nextId = `chat-${Date.now()}`;
    followLatestRef.current = true;
    setSessions((items) => [...items, { id: nextId, title: "新会话", messages: [] }]);
    setActiveId(nextId);
    setError("");
    setQuote("");
    setQuestion("");
    setScope(fallbackScope);
  }

  const scopeHint = quote
    ? scope === "current_quote"
      ? "仅引用文本，不附带节/章背景"
      : `引用文本 + ${SCOPE_LABEL[scope]}背景`
    : `直接提问 · ${SCOPE_LABEL[scope]}背景`;

  return (
    <aside className={`chat-rail${sessionsCollapsed ? " chat-rail-phone" : ""}`} aria-label="AI 聊天" hidden={!open} style={{
      position: "relative", display: open ? "flex" : "none",
      flexDirection: "column", gap: sessionsCollapsed ? 6 : 12, padding: sessionsCollapsed ? 4 : 14, borderRadius: 14,
      border: "1px solid var(--line)", background: "color-mix(in srgb, var(--surface) 92%, transparent)", minHeight: 0,
    }}>
      <header className="chat-rail-head" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
        <h2 className="chat-title">Tips</h2>
        <button className="btn btn-quiet btn-sm" onClick={() => onOpenChange(false)} aria-label="折叠聊天（Shift+F6）" title="折叠聊天（Shift + F6）">⇥</button>
      </header>

      <div className="panel chat-scope" style={{ flex: "0 0 auto", padding: 8 }} aria-label="上下文范围">
        <div className="seg" role="group" aria-label="上下文范围">
          {(Object.entries(SCOPE_LABEL) as [ChatScope, string][]).map(([value, label]) => {
            const disabled = value === "current_quote" ? !quote : value === "current_section" ? !currentSection : false;
            const title = value === "current_quote" && !quote
              ? "先在教程正文中选择一段文字；此范围不附带节或章背景"
              : value === "current_section" && !currentSection
                ? "当前章没有可识别的节"
                : undefined;
            return (
              <button key={value} aria-pressed={scope === value} disabled={disabled} title={title}
                onClick={() => chooseScope(value)}>{label}</button>
            );
          })}
        </div>
        {quote && (
          <div className="chat-quote-flag" aria-label="已选引用">
            <span className="chat-quote-text">已选引用：{quote.slice(0, 100)}{quote.length > 100 ? "…" : ""}</span>
            <button className="btn btn-quiet btn-sm" aria-label="删除引用" onClick={clearQuote}>✕</button>
          </div>
        )}
      </div>

      {width >= 300 && !sessionsCollapsed && (
        <div className="panel chat-sessions" style={{ flex: "0 0 auto", maxHeight: 96, overflow: "auto", padding: 7, fontSize: 12 }} aria-label="聊天会话">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
            <small className="muted">会话</small>
            <button className="btn btn-quiet btn-sm" onClick={newSession}>＋ 新会话</button>
          </div>
          <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 3 }}>
            {sessions.map((s) => (
              <li key={s.id}>
                <button className="btn btn-quiet btn-sm" aria-pressed={s.id === activeId}
                  style={{ width: "100%", justifyContent: "flex-start" }}
                  onClick={() => { setActiveId(s.id); setError(""); }}>
                  {s.title}
                  <span className="muted" style={{ marginLeft: "auto" }}>{s.messages.length}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {width >= 300 && sessionsCollapsed && (
        <details className="panel chat-sessions chat-sessions-collapsed" aria-label="聊天会话" style={{ flex: "0 0 auto", padding: "7px 10px", fontSize: 12 }}>
          <summary style={{ cursor: "pointer" }}>
            会话（{sessions.length}）
            <button className="btn btn-quiet btn-sm" onClick={(e) => { e.preventDefault(); e.stopPropagation(); newSession(); }}>＋ 新会话</button>
          </summary>
          <ul style={{ listStyle: "none", margin: "6px 0 0", padding: 0, display: "grid", gap: 3 }}>
            {sessions.map((s) => (
              <li key={s.id}>
                <button className="btn btn-quiet btn-sm" aria-pressed={s.id === activeId}
                  style={{ width: "100%", justifyContent: "flex-start" }}
                  onClick={() => { setActiveId(s.id); setError(""); }}>
                  {s.title}
                  <span className="muted" style={{ marginLeft: "auto" }}>{s.messages.length}</span>
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="chat-messages" ref={messagesRef} role="log" aria-live="polite" aria-relevant="additions" aria-busy={busy} aria-label="聊天消息"
        onScroll={() => {
          const node = messagesRef.current;
          if (node) followLatestRef.current = node.scrollHeight - node.scrollTop - node.clientHeight < 48;
        }}
        style={{ flex: "1 1 0", minHeight: 0, overflowY: "auto", display: "grid", gap: 8, alignContent: "start", paddingRight: 2 }}>
        <div className="chat-message-list" ref={messagesContentRef}>
          {active?.messages.map((m) => (
            <article key={m.id} className="panel panel-pad"
              style={{ borderColor: m.role === "user" ? "var(--primary)" : "var(--line)", padding: 7, fontSize: 12 }} aria-label={m.role === "user" ? "用户消息" : "模型回答"}>
              <b className="muted" style={{ fontSize: 12 }}>{m.role === "user" ? "我" : "助手"}</b>
              {m.quote && <p className="hint" style={{ marginTop: 4 }}>引用 · {SCOPE_LABEL[m.scope ?? scope]}</p>}
              {m.role === "assistant"
                ? <div className="chat-prose" style={{ marginTop: 4 }}><Prose source={m.content} /></div>
                : <div className="chat-user-text" style={{ whiteSpace: "pre-wrap", marginTop: 4 }}>{m.content}</div>}
            </article>
          ))}
        </div>
        {busy && <p className="hint" role="status">正在请求模型…</p>}
      </div>

      <form className="panel panel-pad chat-compose" style={{ flex: "0 0 auto", padding: 8, display: "grid", gap: 6 }} onSubmit={submit}>
        {pendingReceipt && (
          <div className="banner banner-warn" role="alert" style={{ margin: 0 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <span>上一条消息结果未知，可能已经产生回答。</span>
              <button type="button" className="btn btn-sm" aria-busy={receiptBusy} disabled={receiptBusy} onClick={() => void queryChatReceipt()}>查询回执</button>
              {canDismissPending && <button type="button" className="btn btn-quiet btn-sm" onClick={dismissPendingReceipt}>停止等待并继续</button>}
            </div>
            {canDismissPending && <small className="muted" style={{ display: "block", marginTop: 4 }}>回执未找到；停止等待会保留未确认记录，但重新提问可能产生第二次模型调用。</small>}
          </div>
        )}
        {unknownNotice && (
          <div className="banner banner-warn" role="status" style={{ margin: 0, display: "flex", gap: 8, alignItems: "flex-start" }}>
            <span style={{ flex: "1 1 auto" }}>{unknownNotice}</span>
            <button type="button" className="btn btn-quiet btn-sm" aria-label="关闭未确认提示" onClick={() => setUnknownNotice("")}>✕</button>
          </div>
        )}
        {error && <p className="err" role="alert" style={{ margin: 0 }}>{error}</p>}
        <label className="sr-only" htmlFor="reader-chat-input">聊天输入</label>
        <textarea ref={textareaRef} id="reader-chat-input" className="chat-input" value={question} rows={2}
          enterKeyHint="send" autoComplete="off" placeholder="输入问题，Enter 发送"
          style={{ resize: "none", minHeight: 58, maxHeight: 120 }}
          onFocus={() => scrollToLatest()}
          onChange={(e) => setQuestion(e.target.value)}
          onCompositionStart={() => { composingRef.current = true; }}
          onCompositionEnd={() => {
            composingRef.current = false;
            compositionEndedAtRef.current = performance.now();
          }}
          onKeyDown={(e) => {
            const imeEnter = composingRef.current
              || e.nativeEvent.isComposing
              || e.nativeEvent.keyCode === 229
              || performance.now() - compositionEndedAtRef.current < 50;
            if (e.key === "Enter" && !e.shiftKey && !imeEnter) {
              e.preventDefault();
              void submit(e);
            }
          }}
        />
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
          <small className="muted chat-compose-meta">问答仅当前页面有效 · {scopeHint}</small>
          <button className="btn btn-primary btn-sm" type="submit" disabled={busy || Boolean(pendingReceipt) || !chatIdentityReady || !question.trim()}>发送</button>
        </div>
      </form>
    </aside>
  );
}
