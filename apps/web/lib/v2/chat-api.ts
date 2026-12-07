"use client";

// Reader chat uses the v2 backend chat route (/api/v2/chat, secured：会话+CSRF+幂等键)。
// The backend—not the browser—owns model selection, provider calls and ModelCallLog accounting.
import { act, ApiError, explain, isUnknownActionOutcome, newKey, UnknownOutcomeError } from "./client";

export type ChatScope = "current_quote" | "current_section" | "current_chapter";

export type ChatContextUnit = {
  unit_id: string;
  title?: string;
  body: string;
  unit_hash: string;
  body_hash: string;
};

export type ChatQuoteBinding = {
  unit_id: string;
  unit_hash: string;
  quote_hash: string;
};

export type ChatMessageView = {
  id: string;
  role: "user" | "assistant";
  content: string;
  quote?: string;
  scope?: ChatScope;
  created_at?: string;
};

export type ChatSendInput = {
  task_id: string;
  artifact_id: string;
  version_id: string;
  content_hash: string;
  question: string;
  scope: ChatScope;
  context_units: ChatContextUnit[];
  selected_quote?: string | null;
  quote_binding?: ChatQuoteBinding | null;
};

export type ChatSendResult = {
  assistant: { id: string; content: string };
  model_call?: {
    provider: string;
    model: string;
    profile_id?: string | null;
    workflow_role?: string | null;
    call_id?: string | null;
    usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number; usage_source?: string };
  } | null;
};

type ReaderChatOptions = { key?: string; signal?: AbortSignal };
type KeyedApiError = ApiError & { actionKey?: string; key?: string };

export function chatResultFromResponse(body: unknown): ChatSendResult {
  if (!body || typeof body !== "object") throw new Error("聊天响应无效");
  const value = body as Record<string, unknown>;
  const assistant = value.assistant as { id?: string; content?: string } | undefined;
  if (!assistant || typeof assistant.content !== "string") {
    throw new Error("聊天响应缺少 assistant.content");
  }
  return {
    assistant: { id: String(assistant.id ?? crypto.randomUUID()), content: assistant.content },
    model_call: (value.model_call as ChatSendResult["model_call"]) ?? null,
  };
}

export function readerChatPendingKey(error: unknown): string | null {
  if (error instanceof UnknownOutcomeError) return error.key;
  if (error instanceof ApiError) {
    const keyed = error as KeyedApiError;
    const key = keyed.key ?? keyed.actionKey;
    return typeof key === "string" && key ? key : null;
  }
  return null;
}

export async function sendReaderChat(input: ChatSendInput, options: ReaderChatOptions = {}): Promise<ChatSendResult> {
  const key = options.key ?? newKey();
  try {
    const body = await act<Record<string, unknown>>("POST", "/chat", {
      task_id: input.task_id,
      artifact_id: input.artifact_id,
      version_id: input.version_id,
      content_hash: input.content_hash,
      question: input.question,
      context_scope: input.scope,
      context_units: input.context_units,
      selected_quote: input.selected_quote ?? null,
      quote_binding: input.quote_binding ?? null,
    }, { kind: "reader_chat", taskId: input.task_id, key }, { signal: options.signal });
    return chatResultFromResponse(body);
  } catch (e) {
    if (e instanceof UnknownOutcomeError) throw e;
    // A structured 5xx with executed=false is a known provider failure, not an
    // unknown action outcome. Only ambiguous transport/outcome errors may enter
    // the receipt flow; otherwise the user can retry the same question cleanly.
    if (e instanceof ApiError && isUnknownActionOutcome(e)) {
      const keyed = e as KeyedApiError;
      keyed.key = key;
      keyed.actionKey = key;
      throw e;
    }
    throw new Error(explain(e));
  }
}
