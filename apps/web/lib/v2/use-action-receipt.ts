"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { clearPending, getReceipt, pendingActions, type PendingAction, type Receipt } from "./client";

export type ActionState =
  | { phase: "idle" }
  | { phase: "requesting"; key: string }
  | { phase: "unknown"; key: string; error?: string }
  | { phase: "checking"; key: string }
  | { phase: "completed"; key: string; response: unknown }
  | { phase: "failed"; key: string; error: string };

export type ActionReceiptEntry = {
  kind: string;
  key: string;
  taskId: string | null;
  state: ActionState;
};

export type ActionReceiptOutcome = {
  kind: string;
  key: string;
  taskId: string | null;
  response: unknown;
};

type Options = {
  kinds: readonly string[];
  taskId?: string | null;
  receiptSupported?: boolean;
  receiptKeyCandidates?: (key: string) => readonly string[];
  onCompleted?: (result: ActionReceiptOutcome) => void | Promise<void>;
  onFailed?: (result: { kind: string; key: string; taskId: string | null; error: string; receipt: Receipt }) => void | Promise<void>;
};

const ACTIVE_PHASES = new Set(["requesting", "unknown", "checking"]);

function pendingForScope(kinds: Set<string>, taskId: string | null | undefined): PendingAction[] {
  const matched = pendingActions().filter((item) =>
    kinds.has(item.action_kind) && (taskId === undefined || item.task_id === taskId));
  // Historical storage may contain the same request under multiple keys. Keep
  // the latest key for that exact request, while preserving distinct requests.
  const byRequest = new Map<string, PendingAction>();
  for (const item of matched) {
    const identity = `${item.action_kind}\u0000${item.task_id ?? ""}\u0000${item.request_hash}`;
    const prior = byRequest.get(identity);
    if (!prior || item.at >= prior.at) byRequest.set(identity, item);
  }
  return [...byRequest.values()].sort((a, b) => a.at - b.at);
}

function receiptError(receipt: Receipt): string {
  const value = receipt.error;
  if (value && typeof value === "object") {
    const message = (value as Record<string, unknown>).message;
    if (typeof message === "string" && message.trim()) return message;
  }
  return "操作已明确失败。";
}

export function useActionReceipts(options: Options) {
  const [entries, setEntries] = useState<ActionReceiptEntry[]>([]);
  const entriesRef = useRef(entries);
  const optionsRef = useRef(options);
  useEffect(() => { entriesRef.current = entries; }, [entries]);
  useEffect(() => { optionsRef.current = options; }, [options]);
  const kindsKey = options.kinds.join("\u0000");
  const scopeKey = `${kindsKey}\u0000${options.taskId === undefined ? "*" : options.taskId ?? "null"}`;
  const restoredScope = useRef<string | null>(null);

  useEffect(() => {
    const kinds = new Set(optionsRef.current.kinds);
    const restored = pendingForScope(kinds, optionsRef.current.taskId).map((item): ActionReceiptEntry => ({
      kind: item.action_kind,
      key: item.key,
      taskId: item.task_id,
      state: { phase: "unknown", key: item.key },
    }));
    if (restoredScope.current !== scopeKey) {
      restoredScope.current = scopeKey;
      setEntries(restored);
      return;
    }
    setEntries((current) => {
      const known = new Set(current.map((item) => `${item.kind}\u0000${item.key}`));
      return [...current, ...restored.filter((item) => !known.has(`${item.kind}\u0000${item.key}`))];
    });
  }, [scopeKey]);

  const upsert = useCallback((kind: string, key: string, taskId: string | null, state: ActionState) => {
    setEntries((current) => {
      const base = state.phase === "requesting"
        ? current.filter((item) => ACTIVE_PHASES.has(item.state.phase))
        : current;
      const index = base.findIndex((item) => item.kind === kind && item.key === key);
      if (index < 0) return [...base, { kind, key, taskId, state }];
      const next = base.slice();
      next[index] = { ...next[index], taskId, state };
      return next;
    });
  }, []);

  const begin = useCallback((kind: string, key: string, taskId: string | null = null) => {
    upsert(kind, key, taskId, { phase: "requesting", key });
  }, [upsert]);

  const markUnknown = useCallback((kind: string, key: string, error?: string, taskId: string | null = null) => {
    upsert(kind, key, taskId, { phase: "unknown", key, ...(error ? { error } : {}) });
  }, [upsert]);

  const markCompleted = useCallback((kind: string, key: string, response: unknown, taskId: string | null = null) => {
    clearPending(key);
    upsert(kind, key, taskId, { phase: "completed", key, response });
  }, [upsert]);

  const markFailed = useCallback((kind: string, key: string, error: string, taskId: string | null = null) => {
    clearPending(key);
    upsert(kind, key, taskId, { phase: "failed", key, error });
  }, [upsert]);

  const dismiss = useCallback((kind: string, key: string) => {
    setEntries((current) => current.filter((item) => {
      if (item.kind !== kind || item.key !== key) return true;
      return ACTIVE_PHASES.has(item.state.phase);
    }));
  }, []);

  const check = useCallback(async (kind: string, key: string) => {
    const current = entriesRef.current.find((item) => item.kind === kind && item.key === key);
    const taskId = current?.taskId ?? (optionsRef.current.taskId === undefined ? null : optionsRef.current.taskId);
    upsert(kind, key, taskId, { phase: "checking", key });
    if (optionsRef.current.receiptSupported === false) {
      upsert(kind, key, taskId, { phase: "unknown", key, error: "结果未知，当前没有可查询回执。" });
      return;
    }
    const candidates = optionsRef.current.receiptKeyCandidates?.(key) ?? [key];
    let receipt: Receipt | null = null;
    try {
      for (const candidate of candidates) {
        const value = await getReceipt(candidate);
        if (value.status !== "not_found") {
          receipt = value;
          break;
        }
      }
    } catch {
      upsert(kind, key, taskId, { phase: "unknown", key, error: "回执查询失败，结果仍未知。" });
      return;
    }
    if (!receipt) {
      upsert(kind, key, taskId, { phase: "unknown", key, error: "尚未查到回执，仍不能断定未执行。" });
      return;
    }
    if (receipt.status === "completed") {
      clearPending(key);
      upsert(kind, key, taskId, { phase: "completed", key, response: receipt.response });
      await optionsRef.current.onCompleted?.({ kind, key, taskId, response: receipt.response });
      return;
    }
    if (receipt.status === "failed") {
      const error = receiptError(receipt);
      clearPending(key);
      upsert(kind, key, taskId, { phase: "failed", key, error });
      await optionsRef.current.onFailed?.({ kind, key, taskId, error, receipt });
      return;
    }
    const error = receipt.status === "running"
      ? "操作仍在进行，请稍后查询。"
      : "回执结果仍未知，请稍后查询。";
    upsert(kind, key, taskId, { phase: "unknown", key, error });
  }, [upsert]);

  const isBlocked = useCallback((kind?: string) => entries.some((item) =>
    ACTIVE_PHASES.has(item.state.phase) && (kind === undefined || item.kind === kind)), [entries]);

  return { entries, begin, markUnknown, markCompleted, markFailed, dismiss, check, isBlocked };
}
