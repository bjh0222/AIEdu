export const COMPOSE_DRAFT_ACTIVE_KEY = "aiedu.compose-draft.v1:active";
export const COMPOSE_DRAFT_PREFIX = "aiedu.compose-draft.v1:";

export type ComposeStep =
  | "task_start"
  | "create_task"
  | "upload_material"
  | "patch_input"
  | "confirm"
  | "start_run";

export type ComposeContent = {
  rawInput: string;
  title: string;
  domain: string;
  scene: string;
  scope: "" | "focused" | "system";
  research: boolean;
  callBudget: number | null;
};

export type ComposeMaterial = {
  hash: string;
  name: string;
  size: number;
  lastModified: number;
  uploadKey: string;
  sourceId: string | null;
  state: "pending" | "uploaded" | "failed" | "unknown";
  error?: string;
};

export type ComposeDraft = {
  schemaVersion: 1;
  composeId: string;
  taskId: string | null;
  inputRevision: number | null;
  materialIds: string[];
  materialHashes: string[];
  pendingKeys: string[];
  materials: ComposeMaterial[];
  content: ComposeContent;
  contextHash: string | null;
  confirmedContextHash: string | null;
  confirmedRevision: number | null;
  taskState: string | null;
  runId: string | null;
  failedStep: ComposeStep | null;
  completedSteps: ComposeStep[];
  failureKind: "failed" | "unknown" | null;
  status: "active" | "failed" | "conflicts" | "completed";
  lastError: string | null;
  createdAt: number;
  updatedAt: number;
};

function keyFor(composeId: string): string {
  return `${COMPOSE_DRAFT_PREFIX}${composeId}`;
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    return null;
  }
}

export function newComposeId(): string {
  return `nt:${crypto.randomUUID()}`;
}

export function loadComposeDraft(composeId: string): ComposeDraft | null {
  const store = storage();
  if (!store) return null;
  try {
    const raw = store.getItem(keyFor(composeId));
    if (!raw) return null;
    const value = JSON.parse(raw) as ComposeDraft;
    if (value.schemaVersion !== 1 || value.composeId !== composeId) return null;
    if (!Array.isArray(value.materialIds) || !Array.isArray(value.materialHashes) || !Array.isArray(value.pendingKeys) || !Array.isArray(value.materials)) return null;
    value.completedSteps = Array.isArray(value.completedSteps) ? value.completedSteps : [];
    return value;
  } catch {
    return null;
  }
}

export function loadActiveComposeDraft(): ComposeDraft | null {
  const store = storage();
  if (!store) return null;
  try {
    const composeId = store.getItem(COMPOSE_DRAFT_ACTIVE_KEY);
    return composeId ? loadComposeDraft(composeId) : null;
  } catch {
    return null;
  }
}

export function saveComposeDraft(draft: ComposeDraft): ComposeDraft {
  const store = storage();
  if (!store) return draft;
  try {
    const latest = loadComposeDraft(draft.composeId);
    if (latest && latest.updatedAt > draft.updatedAt) return latest;
    const next = { ...draft, updatedAt: Math.max(Date.now(), draft.updatedAt, (latest?.updatedAt ?? 0) + 1) };
    store.setItem(keyFor(next.composeId), JSON.stringify(next));
    store.setItem(COMPOSE_DRAFT_ACTIVE_KEY, next.composeId);
    return next;
  } catch {
    return draft;
  }
}

export function createComposeDraft(composeId: string, content: ComposeContent, materials: ComposeMaterial[]): ComposeDraft {
  const now = Date.now();
  return saveComposeDraft({
    schemaVersion: 1,
    composeId,
    taskId: null,
    inputRevision: null,
    materialIds: [],
    materialHashes: [],
    pendingKeys: [],
    materials,
    content,
    contextHash: null,
    confirmedContextHash: null,
    confirmedRevision: null,
    taskState: null,
    runId: null,
    completedSteps: [],
    failedStep: null,
    failureKind: null,
    status: "active",
    lastError: null,
    createdAt: now,
    updatedAt: now,
  });
}

/**
 * Re-read the storage value before applying an update. Async upload/confirm
 * completions can arrive in any order; each one therefore advances the latest
 * draft rather than overwriting a newer state with a stale React snapshot.
 */
export function mutateComposeDraft(composeId: string, update: (draft: ComposeDraft) => ComposeDraft): ComposeDraft | null {
  const latest = loadComposeDraft(composeId);
  if (!latest) return null;
  const next = update(clone(latest));
  next.composeId = composeId;
  next.createdAt = latest.createdAt;
  next.updatedAt = Math.max(Date.now(), latest.updatedAt + 1);
  return saveComposeDraft(next);
}

export function clearComposeDraft(composeId: string): void {
  const store = storage();
  if (!store) return;
  try {
    store.removeItem(keyFor(composeId));
    if (store.getItem(COMPOSE_DRAFT_ACTIVE_KEY) === composeId) store.removeItem(COMPOSE_DRAFT_ACTIVE_KEY);
  } catch {
    /* Clearing a local hint must not turn into a backend delete. */
  }
}
