"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Capabilities, type StartResult } from "@/lib/v2/api";
import { ApiError, act, explain, getReceipt, isUnknownActionOutcome, sha256Hex, type Receipt } from "@/lib/v2/client";
import { useActionReceipts } from "@/lib/v2/use-action-receipt";
import {
  clearComposeDraft,
  createComposeDraft,
  loadActiveComposeDraft,
  mutateComposeDraft,
  newComposeId,
  type ComposeContent,
  type ComposeDraft,
  type ComposeMaterial,
  type ComposeStep,
} from "@/lib/v2/compose-draft";
import ActionReceiptNotice from "@/components/ui/ActionReceiptNotice";

type Conflict = { code?: string; artifact_role?: string; scene?: string; [k: string]: unknown };
type PolishResponse = {
  polished_prompt: string;
  pending_decisions?: string[];
  warnings?: string[];
};
type MaterialSnapshot = { cacheKey: string; file: File; hash: string; bytes: ArrayBuffer };
type Recovery<T> =
  | { state: "not_needed" }
  | { state: "recovered"; response: T }
  | { state: "retry" }
  | { state: "blocked" };

function pendingPlaceholder(item: string): string {
  return item.startsWith("【待裁决｜") ? item : `【待裁决｜大方向事项】${item}`;
}

const START_ACTION_KINDS = ["task_start", "create_task", "upload_material", "patch_input", "confirm", "start_run"] as const;

const SCENE_TEXT: Record<string, string> = {
  default_tutorial: "通用教程", knowledge_tutorial: "知识讲解", practical_tutorial: "实践操作", reading_guide: "阅读指引",
  exercise: "练习", exam_paper: "试卷", exam: "试卷",
};

function conflictText(c: Conflict): string {
  if (c.code === "SPEC_CONFLICT") return `产物“${c.artifact_role ?? "tutorial"}”同时匹配了多个互相冲突的规范，系统不会替你选择。`;
  if (c.code === "UNSUPPORTED_SCENE") return `不认识的模式“${c.scene}”。`;
  if (c.code === "ANSWER_REQUIRES_QUESTIONS") return "要求了答案，但没有要求题目。";
  return `需要你确认：${c.code ?? "未命名的冲突"}`;
}

function bodyOfContent(content: ComposeContent): Record<string, unknown> {
  const body: Record<string, unknown> = { raw_input: content.rawInput, mode: "configured" };
  if (content.title.trim()) body.title = content.title.trim();
  if (content.domain) body.domain_key = content.domain;
  if (content.scene === "training" || content.rawInput.includes("编程仿真训练")) {
    body.spec_bindings = [{ artifact_role: "training", scene: "training" }];
    body.execution_policy = { training: true, kb_promotion: false,
      training_call_budget: content.callBudget };
    return body;
  }
  if (content.scope) body.generation_scope = content.scope;
  if (content.scene) body.spec_bindings = [{ artifact_role: content.scene === "exam_paper" ? "paper" : content.scene === "exercise" ? "exercise" : "tutorial", scene: content.scene }];
  body.execution_policy = {
    structured_arrangement: true,
    quality_loop: true,
    task_adaptive_format: true,
    quality_profile: "correctness_only.v1",
    criterion_assessment: false,
    quality_layers: { correctness: true, completeness: false, quality_specific: false },
    optimization_policy: {
      policy_version: "aiedu.repair.v2",
      enabled: true,
      max_attempts_per_finding: 2,
      max_repair_rounds_per_run: 2,
      root_call_budget: content.callBudget,
    },
  };
  if (content.research) {
    body.research_request = {
      enabled: true,
      public_topic: {
        domain_key: content.domain || null,
        scene: content.scene || null,
        requested_artifacts: content.scene
          ? [content.scene === "exam_paper" ? "paper" : content.scene === "exercise" ? "exercise" : "tutorial"]
          : ["tutorial"],
      },
    };
  }
  return body;
}

function inputOfBody(body: Record<string, unknown>): Record<string, unknown> {
  return {
    ...Object.fromEntries(Object.entries(body).filter(([key]) => key !== "mode")),
    title: (body.title as string) ?? "新学习任务",
  };
}

function addUnique<T>(values: T[], value: T): T[] {
  return values.includes(value) ? values : [...values, value];
}

function addStep(steps: ComposeStep[], step: ComposeStep): ComposeStep[] {
  return steps.includes(step) ? steps : [...steps, step];
}

function withPending(draft: ComposeDraft, key: string): ComposeDraft {
  return { ...draft, pendingKeys: addUnique(draft.pendingKeys, key) };
}

function withoutPending(draft: ComposeDraft, key: string): ComposeDraft {
  return { ...draft, pendingKeys: draft.pendingKeys.filter((item) => item !== key) };
}

function responseObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function receiptResponse<T>(receipt: Receipt): T | null {
  const response = responseObject(receipt).response;
  return response && typeof response === "object" ? response as T : null;
}

function receiptFailure(receipt: Receipt): string {
  const error = responseObject(receipt).error;
  if (error && typeof error === "object") {
    const message = responseObject(error).message;
    if (typeof message === "string" && message.trim()) return message;
  }
  return "原操作已明确失败。";
}

function materialFileKey(file: File): string {
  return `${file.name}\u0000${file.size}\u0000${file.lastModified}\u0000${file.type}`;
}

function materialProgressLabel(material: ComposeMaterial): string {
  if (material.sourceId) return "已上传";
  if (material.state === "unknown") return "回执未知";
  if (material.state === "failed") return "待重试";
  return "待续传";
}

function missingStepLabel(draft: ComposeDraft): string {
  if (!draft.taskId) return draft.materials.length ? "创建任务" : "创建并启动任务";
  if (draft.materials.some((item) => !item.sourceId)) return "上传资料";
  if (!draft.completedSteps.includes("patch_input")) return "写入任务输入";
  if (!draft.completedSteps.includes("confirm")) return "确认任务";
  return "启动生成";
}
export default function NewTask() {
  const router = useRouter();
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [capsError, setCapsError] = useState("");
  const [domain, setDomain] = useState("");
  const [scene, setScene] = useState("");
  const [scope, setScope] = useState<"" | "focused" | "system">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [polishing, setPolishing] = useState(false);
  const [pendingDecisions, setPendingDecisions] = useState<string[]>([]);
  const [conflicts, setConflicts] = useState<{ taskId: string; list: Conflict[] } | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [research, setResearch] = useState(true);
  const [callBudget, setCallBudget] = useState<number | null>(null);
  const [draft, setDraft] = useState<ComposeDraft | null>(null);
  const [draftNotice, setDraftNotice] = useState("");

  const draftRef = useRef<ComposeDraft | null>(null);
  const materialCacheRef = useRef(new Map<string, MaterialSnapshot>());
  const startInFlightRef = useRef(false);
  const restoredRef = useRef(false);

  function rememberDraft(next: ComposeDraft | null) {
    draftRef.current = next;
    setDraft(next);
    return next;
  }

  function applyDraftToForm(value: ComposeDraft) {
    setText(value.content.rawInput);
    setTitle(value.content.title);
    setDomain(value.content.domain);
    setScene(value.content.scene);
    setScope(value.content.scope);
    setResearch(value.content.research);
    setCallBudget(value.content.callBudget);
    setPendingDecisions([]);
  }

  useEffect(() => {
    api.capabilities().then(setCaps).catch((e) => setCapsError(explain(e)));
  }, []);

  useEffect(() => {
    if (restoredRef.current) return;
    restoredRef.current = true;
    const restored = loadActiveComposeDraft();
    if (!restored) return;
    rememberDraft(restored);
    applyDraftToForm(restored);
  }, []);

  const paidOk = caps?.paid_calls_enabled ?? false;
  const materialsReady = caps?.materials.resource_policy_status === "ready";
  const training = scene === "training" || text.includes("编程仿真训练");
  const advanced = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (training && advanced.current) advanced.current.open = true;
  }, [training]);
  const scenes = useMemo(() => caps?.scenes.filter((s) => s !== "exam") ?? [], [caps]);

  function currentContent(): ComposeContent {
    return { rawInput: training && !text.trim() ? "编程仿真训练" : text, title, domain, scene, scope, research, callBudget };
  }

  function updateDraft(composeId: string, update: (value: ComposeDraft) => ComposeDraft): ComposeDraft | null {
    const next = mutateComposeDraft(composeId, update);
    return next ? rememberDraft(next) : null;
  }

  function applyReceiptToDraft(kind: string, key: string, taskId: string | null, response: unknown) {
    const active = draftRef.current;
    if (!active) return null;
    const value = responseObject(response);
    return updateDraft(active.composeId, (current) => {
      let next = withoutPending(current, key);
      if (kind === "create_task" || kind === "task_start") {
        if (typeof value.task_id !== "string") return next;
        next = {
          ...next,
          taskId: value.task_id,
          inputRevision: typeof value.input_revision === "number" ? value.input_revision : next.inputRevision ?? 1,
          contextHash: typeof value.context_hash === "string" ? value.context_hash : next.contextHash,
          runId: typeof value.run_id === "string" ? value.run_id : next.runId,
          taskState: typeof value.task_state === "string" ? value.task_state : next.taskState,
          completedSteps: addStep(next.completedSteps, kind as ComposeStep),
        };
      } else if (kind === "upload_material") {
        if (typeof value.source_id !== "string") return next;
        const material = next.materials.find((item) => item.uploadKey === key);
        if (!material) return next;
        next = {
          ...next,
          materialIds: addUnique(next.materialIds, value.source_id),
          materialHashes: addUnique(next.materialHashes, material.hash),
          materials: next.materials.map((item) => item.hash === material.hash ? { ...item, sourceId: value.source_id as string, state: "uploaded", error: undefined } : item),
          completedSteps: addStep(next.completedSteps, "upload_material"),
        };
      } else if (kind === "patch_input") {
        next = {
          ...next,
          inputRevision: typeof value.input_revision === "number" ? value.input_revision : next.inputRevision,
          contextHash: typeof value.context_hash === "string" ? value.context_hash : next.contextHash,
          taskState: typeof value.task_state === "string" ? value.task_state : next.taskState,
          confirmedContextHash: null,
          confirmedRevision: null,
          completedSteps: addStep(next.completedSteps, "patch_input"),
        };
      } else if (kind === "confirm") {
        next = {
          ...next,
          confirmedRevision: typeof value.input_revision === "number" ? value.input_revision : next.confirmedRevision,
          confirmedContextHash: typeof value.context_hash === "string" ? value.context_hash : next.confirmedContextHash,
          taskState: typeof value.task_state === "string" ? value.task_state : next.taskState,
          completedSteps: addStep(next.completedSteps, "confirm"),
        };
      } else if (kind === "start_run") {
        next = {
          ...next,
          runId: typeof value.run_id === "string" ? value.run_id : next.runId,
          taskState: typeof value.task_state === "string" ? value.task_state : next.taskState,
          completedSteps: addStep(next.completedSteps, "start_run"),
        };
      }
      return { ...next, failedStep: null, failureKind: null, status: "active", lastError: null, taskId: taskId ?? next.taskId };
    });
  }

  function completeComposeAndNavigate(taskId: string) {
    const active = draftRef.current;
    if (active) clearComposeDraft(active.composeId);
    rememberDraft(null);
    setConflicts(null);
    setError("");
    router.push(`/tasks/${taskId}`);
  }

  const polishReceipts = useActionReceipts({
    kinds: ["prompt_polish"],
    taskId: null,
    onCompleted: ({ response }) => applyPolishResponse(response),
  });
  const startReceipts = useActionReceipts({
    kinds: START_ACTION_KINDS,
    onCompleted: ({ kind, key, taskId, response }) => {
      applyReceiptToDraft(kind, key, taskId, response);
      const value = responseObject(response);
      if ((kind === "task_start" || kind === "start_run") && typeof value.task_id === "string") {
        completeComposeAndNavigate(value.task_id);
      } else if (kind === "start_run" && taskId) {
        completeComposeAndNavigate(taskId);
      }
    },
  });

  const draftUploadedCount = draft?.materials.filter((item) => !!item.sourceId).length ?? 0;
  const recoveryVisible = !!draft && !busy && (
    !!draft.taskId || !!draft.failedStep || draft.pendingKeys.length > 0 || draft.status === "conflicts"
  );
  const draftMissingFiles = draft?.materials.filter((item) => !item.sourceId).length ?? 0;
  const trainingConversion = training && files.length > 0;
  const minimumCalls = trainingConversion ? 2 : training ? 3 : 1;
  const requirement = training ? text.replaceAll("编程仿真训练", "").replace(/[：:，,。.!！?？\-—\s]/g, "") : text.trim();
  const canStart = !!caps && paidOk && (trainingConversion || requirement.length > 0) && !busy && !polishing && !startReceipts.isBlocked() && !polishReceipts.isBlocked()
    && (files.length === 0 || materialsReady)
    && (callBudget === null || Number.isInteger(callBudget) && callBudget >= minimumCalls);

  async function materialSnapshots(selected: File[]): Promise<MaterialSnapshot[]> {
    const output: MaterialSnapshot[] = [];
    const seenHashes = new Set<string>();
    for (const file of selected) {
      const cacheKey = materialFileKey(file);
      let cached = materialCacheRef.current.get(cacheKey);
      if (!cached) {
        const bytes = await file.arrayBuffer();
        const hash = await sha256Hex(new Uint8Array(bytes));
        cached = { cacheKey, file, hash, bytes };
        materialCacheRef.current.set(cacheKey, cached);
      }
      if (!seenHashes.has(cached.hash)) {
        seenHashes.add(cached.hash);
        output.push(cached);
      }
    }
    return output;
  }

  function mergeMaterials(composeId: string, current: ComposeMaterial[], snapshots: MaterialSnapshot[]): ComposeMaterial[] {
    const next = current.map((item) => ({
      ...item,
      uploadKey: item.uploadKey || `${composeId}:material:${item.hash}`,
    }));
    for (const snapshot of snapshots) {
      const existing = next.find((item) => item.hash === snapshot.hash);
      if (existing) {
        existing.name = snapshot.file.name;
        existing.size = snapshot.file.size;
        existing.lastModified = snapshot.file.lastModified;
      } else {
        next.push({
          hash: snapshot.hash,
          name: snapshot.file.name,
          size: snapshot.file.size,
          lastModified: snapshot.file.lastModified,
          uploadKey: `${composeId}:material:${snapshot.hash}`,
          sourceId: null,
          state: "pending",
        });
      }
    }
    return next;
  }

  async function prepareDraft(): Promise<{ draft: ComposeDraft; snapshots: MaterialSnapshot[] }> {
    const snapshots = await materialSnapshots(files);
    const content = currentContent();
    const active = draftRef.current ?? loadActiveComposeDraft();
    if (active) {
      const next = updateDraft(active.composeId, (value) => ({
        ...value,
        content,
        materials: mergeMaterials(active.composeId, value.materials, snapshots),
      }));
      if (!next) throw new Error("无法恢复本地草稿");
      return { draft: next, snapshots };
    }
    const composeId = newComposeId();
    const created = createComposeDraft(composeId, content, mergeMaterials(composeId, [], snapshots));
    rememberDraft(created);
    setDraftNotice("");
    return { draft: created, snapshots };
  }

  async function recoverPendingReceipt<T>(draftValue: ComposeDraft, kind: ComposeStep, key: string, taskId: string | null): Promise<Recovery<T>> {
    if (!draftValue.pendingKeys.includes(key)) return { state: "not_needed" };
    try {
      const receipt = await getReceipt(key);
      if (receipt.status === "completed") {
        const response = receiptResponse<T>(receipt);
        if (!response) {
          updateDraft(draftValue.composeId, (value) => ({ ...value, status: "failed", failedStep: kind, failureKind: "unknown", lastError: "回执已完成，但缺少可恢复的结果。" }));
          setError("回执已完成，但缺少可恢复的结果；没有重新提交请求。");
          return { state: "blocked" };
        }
        startReceipts.markCompleted(kind, key, response, taskId);
        return { state: "recovered", response };
      }
      if (receipt.status === "failed") {
        const message = receiptFailure(receipt);
        updateDraft(draftValue.composeId, (value) => ({
          ...withoutPending(value, key),
          status: "failed",
          failedStep: kind,
          failureKind: "failed",
          lastError: message,
        }));
        startReceipts.markFailed(kind, key, message, taskId);
        return { state: "retry" };
      }
      const message = receipt.status === "running" ? "原操作仍在进行，请稍后继续查询。" : "尚未确认原操作结果，不会重复提交。";
      updateDraft(draftValue.composeId, (value) => ({ ...value, status: "failed", failedStep: kind, failureKind: "unknown", lastError: message }));
      startReceipts.markUnknown(kind, key, message, taskId);
      setError(message);
      return { state: "blocked" };
    } catch (e) {
      const message = `回执查询失败，原操作结果仍未知：${explain(e)}`;
      updateDraft(draftValue.composeId, (value) => ({ ...value, status: "failed", failedStep: kind, failureKind: "unknown", lastError: message }));
      startReceipts.markUnknown(kind, key, message, taskId);
      setError(message);
      return { state: "blocked" };
    }
  }

  async function runComposeStep<T>(
    draftValue: ComposeDraft,
    kind: ComposeStep,
    key: string,
    taskId: string | null,
    prepare: (value: ComposeDraft) => ComposeDraft,
    run: () => Promise<T>,
    succeed: (value: ComposeDraft, result: T) => ComposeDraft,
  ): Promise<T> {
    updateDraft(draftValue.composeId, (value) => withPending({
      ...prepare(value),
      status: "active",
      failedStep: null,
      failureKind: null,
      lastError: null,
    }, key));
    startReceipts.begin(kind, key, taskId);
    try {
      const result = await run();
      updateDraft(draftValue.composeId, (value) => ({
        ...succeed(value, result),
        pendingKeys: withoutPending(value, key).pendingKeys,
        status: "active",
        failedStep: null,
        failureKind: null,
        lastError: null,
      }));
      startReceipts.markCompleted(kind, key, result, taskId);
      return result;
    } catch (e) {
      const unknown = isUnknownActionOutcome(e);
      const message = explain(e);
      updateDraft(draftValue.composeId, (value) => ({
        ...(unknown ? value : withoutPending(value, key)),
        status: "failed",
        failedStep: kind,
        failureKind: unknown ? "unknown" : "failed",
        lastError: message,
      }));
      if (unknown) startReceipts.markUnknown(kind, key, message, taskId);
      else startReceipts.markFailed(kind, key, message, taskId);
      throw e;
    }
  }

  function applyCreated(draftValue: ComposeDraft, result: StartResult): ComposeDraft {
    return {
      ...draftValue,
      taskId: result.task_id,
      inputRevision: result.input_revision ?? draftValue.inputRevision ?? 1,
      contextHash: result.context_hash ?? draftValue.contextHash,
      taskState: result.task_state ?? draftValue.taskState ?? "draft",
      completedSteps: addStep(draftValue.completedSteps, "create_task"),
    };
  }

  function applyUploaded(draftValue: ComposeDraft, material: ComposeMaterial, sourceId: string): ComposeDraft {
    return {
      ...draftValue,
      materialIds: addUnique(draftValue.materialIds, sourceId),
      materialHashes: addUnique(draftValue.materialHashes, material.hash),
      materials: draftValue.materials.map((item) => item.hash === material.hash ? { ...item, sourceId, state: "uploaded", error: undefined } : item),
      completedSteps: addStep(draftValue.completedSteps, "upload_material"),
    };
  }

  async function executeDirectStart(composeId: string) {
    const active = draftRef.current;
    if (!active) return;
    const key = `${composeId}:start`;
    const recovered = await recoverPendingReceipt<StartResult>(active, "task_start", key, null);
    if (recovered.state === "blocked") return;
    let result: StartResult;
    if (recovered.state === "recovered") {
      result = recovered.response;
      applyReceiptToDraft("task_start", key, null, result);
    } else {
      result = await runComposeStep(
        active, "task_start", key, null,
        (value) => value,
        () => api.taskStart(bodyOfContent(active.content) as never, key),
        (value, started) => ({ ...applyCreated(value, started), runId: started.run_id }),
      );
    }
    if (result.conflicts && result.conflicts.length) {
      updateDraft(composeId, (value) => ({
        ...value,
        taskId: result.task_id,
        status: "conflicts",
        taskState: result.task_state ?? value.taskState,
        failedStep: null,
        failureKind: null,
        lastError: "需要你确认模式或规范冲突。",
      }));
      setConflicts({ taskId: result.task_id, list: result.conflicts as Conflict[] });
      return;
    }
    completeComposeAndNavigate(result.task_id);
  }

  async function executeMaterialCompose(composeId: string, snapshots: MaterialSnapshot[]) {
    let active = draftRef.current;
    if (!active) return;
    let taskId = active.taskId;
    let created: StartResult | null = null;

    if (!taskId) {
      const createKey = `${composeId}:create`;
      const recovered = await recoverPendingReceipt<StartResult>(active, "create_task", createKey, null);
      if (recovered.state === "blocked") return;
      if (recovered.state === "recovered") {
        created = recovered.response;
        applyReceiptToDraft("create_task", createKey, null, created);
      } else {
        const input = inputOfBody(bodyOfContent(active.content));
        created = await runComposeStep(
          active, "create_task", createKey, null,
          (value) => value,
          () => api.createTask(input as never, createKey),
          applyCreated,
        );
      }
      taskId = created.task_id;
    }

    active = draftRef.current;
    if (!active || !taskId) throw new Error("任务已创建，但本地草稿没有恢复任务引用");

    const snapshotByHash = new Map(snapshots.map((snapshot) => [snapshot.hash, snapshot]));
    for (const material of [...active.materials]) {
      if (material.sourceId) continue;
      const snapshot = snapshotByHash.get(material.hash);
      if (!snapshot) {
        const message = `请重新选择“${material.name}”或内容相同的文件后继续；已上传资料不会重复上传。`;
        updateDraft(composeId, (value) => ({
          ...value,
          status: "failed",
          failedStep: "upload_material",
          failureKind: "failed",
          lastError: message,
        }));
        setError(message);
        return;
      }

      const recovered = await recoverPendingReceipt<{ source_id: string }>(active, "upload_material", material.uploadKey, taskId);
      if (recovered.state === "blocked") return;
      if (recovered.state === "recovered") {
        applyReceiptToDraft("upload_material", material.uploadKey, taskId, recovered.response);
      } else {
        const revision = active.inputRevision ?? 1;
        try {
          await runComposeStep(
            active, "upload_material", material.uploadKey, taskId,
            (value) => ({
              ...value,
              materials: value.materials.map((item) => item.hash === material.hash ? { ...item, state: "pending", error: undefined } : item),
            }),
            () => act<{ source_id: string }>("POST", `/tasks/${taskId}/materials`, null, {
              kind: "upload_material",
              taskId,
              expectedRevision: revision,
              key: material.uploadKey,
            }, {
              rawBody: snapshot.bytes,
              headers: {
                "X-Filename-UTF8": encodeURIComponent(snapshot.file.name),
                "X-Expected-Revision": String(revision),
                "Content-Type": "application/octet-stream",
              },
              bodyForHash: { name: snapshot.file.name, sha256: snapshot.hash },
            }),
            (value, result) => applyUploaded(value, material, result.source_id),
          );
        } catch (e) {
          const unknown = isUnknownActionOutcome(e);
          updateDraft(composeId, (value) => ({
            ...value,
            materials: value.materials.map((item) => item.hash === material.hash ? {
              ...item,
              state: unknown ? "unknown" : "failed",
              error: explain(e),
            } : item),
          }));
          throw e;
        }
      }
      active = draftRef.current;
      if (!active) return;
    }

    active = draftRef.current;
    if (!active) return;
    const allUploaded = active.materials.every((item) => !!item.sourceId);
    if (!allUploaded) throw new Error("仍有资料尚未上传，不能写入任务输入");
    updateDraft(composeId, (value) => ({ ...value, completedSteps: addStep(value.completedSteps, "upload_material") }));

    active = draftRef.current;
    if (!active || !taskId) return;
    const revision = active.inputRevision ?? 1;
    const patchBody = {
      expected_revision: revision,
      input: { ...inputOfBody(bodyOfContent(active.content)), material_ids: active.materialIds.slice() },
    };
    const patchKey = `${composeId}:patch:${revision}:${(await sha256Hex(JSON.stringify(patchBody))).slice(0, 16)}`;
    const recoveredPatch = await recoverPendingReceipt<StartResult>(active, "patch_input", patchKey, taskId);
    if (recoveredPatch.state === "blocked") return;
    let patched: StartResult;
    if (recoveredPatch.state === "recovered") {
      patched = recoveredPatch.response;
      applyReceiptToDraft("patch_input", patchKey, taskId, patched);
    } else {
      patched = await runComposeStep(
        active, "patch_input", patchKey, taskId,
        (value) => value,
        () => api.patchInput(taskId as string, patchBody as never, patchKey),
        (value, result) => ({
          ...value,
          inputRevision: result.input_revision ?? revision,
          contextHash: result.context_hash ?? value.contextHash,
          taskState: result.task_state ?? "draft",
          confirmedContextHash: null,
          confirmedRevision: null,
          completedSteps: addStep(value.completedSteps, "patch_input"),
        }),
      );
    }
    if (patched.task_state === "awaiting_input") {
      updateDraft(composeId, (value) => ({
        ...value,
        status: "conflicts",
        taskState: "awaiting_input",
        failedStep: null,
        failureKind: null,
        lastError: "需要你确认模式或规范冲突。",
      }));
      setConflicts({ taskId, list: (patched.conflicts as Conflict[]) ?? [] });
      return;
    }

    active = draftRef.current;
    if (!active || !taskId) return;
    const patchRevision = patched.input_revision ?? active.inputRevision ?? revision + 1;
    const patchContextHash = patched.context_hash ?? active.contextHash;
    if (!patchContextHash) throw new Error("任务输入已保存，但缺少确认所需的上下文 hash");
    const confirmBody = { expected_revision: patchRevision, context_hash: patchContextHash };
    const confirmKey = `${composeId}:confirm:${patchRevision}:${patchContextHash.slice(0, 16)}`;
    const recoveredConfirm = await recoverPendingReceipt<StartResult>(active, "confirm", confirmKey, taskId);
    if (recoveredConfirm.state === "blocked") return;
    let confirmed: StartResult;
    if (recoveredConfirm.state === "recovered") {
      confirmed = recoveredConfirm.response;
      applyReceiptToDraft("confirm", confirmKey, taskId, confirmed);
    } else {
      confirmed = await runComposeStep(
        active, "confirm", confirmKey, taskId,
        (value) => value,
        () => api.confirm(taskId as string, confirmBody, confirmKey),
        (value, result) => ({
          ...value,
          confirmedRevision: result.input_revision ?? patchRevision,
          confirmedContextHash: result.context_hash ?? patchContextHash,
          taskState: result.task_state ?? "confirmed",
          completedSteps: addStep(value.completedSteps, "confirm"),
        }),
      );
    }

    active = draftRef.current;
    if (!active || !taskId) return;
    const confirmedRevision = confirmed.input_revision ?? active.confirmedRevision ?? patchRevision;
    const confirmedContextHash = confirmed.context_hash ?? active.confirmedContextHash ?? patchContextHash;
    const runBody = { expected_revision: confirmedRevision, confirmed_context_hash: confirmedContextHash, mode: "configured" as const };
    const runKey = `${composeId}:run:${confirmedRevision}:${confirmedContextHash.slice(0, 16)}`;
    const recoveredRun = await recoverPendingReceipt<StartResult>(active, "start_run", runKey, taskId);
    if (recoveredRun.state === "blocked") return;
    if (recoveredRun.state === "recovered") {
      applyReceiptToDraft("start_run", runKey, taskId, recoveredRun.response);
    } else {
      await runComposeStep(
        active, "start_run", runKey, taskId,
        (value) => value,
        () => api.startRun(taskId as string, runBody, runKey),
        (value, result) => ({
          ...value,
          runId: result.run_id,
          taskState: result.task_state ?? "running",
          completedSteps: addStep(value.completedSteps, "start_run"),
        }),
      );
    }
    completeComposeAndNavigate(taskId);
  }

  async function submitCompose() {
    if (startInFlightRef.current) return;
    startInFlightRef.current = true;
    setBusy(true);
    setError("");
    setConflicts(null);
    setDraftNotice("");
    try {
      const prepared = await prepareDraft();
      if (prepared.draft.materials.length > 0) await executeMaterialCompose(prepared.draft.composeId, prepared.snapshots);
      else await executeDirectStart(prepared.draft.composeId);
    } catch (e) {
      setError(explain(e));
    } finally {
      startInFlightRef.current = false;
      setBusy(false);
    }
  }

  async function resumeDraft() {
    if (startInFlightRef.current) return;
    startInFlightRef.current = true;
    setBusy(true);
    setError("");
    setDraftNotice("");
    try {
      const active = draftRef.current ?? loadActiveComposeDraft();
      if (!active) {
        setError("没有可继续的草稿。");
        return;
      }
      const snapshots = await materialSnapshots(files);
      const next = updateDraft(active.composeId, (value) => ({
        ...value,
        content: currentContent(),
        materials: mergeMaterials(active.composeId, value.materials, snapshots),
      }));
      if (!next) throw new Error("无法读取本地草稿");
      if (next.materials.length > 0) await executeMaterialCompose(next.composeId, snapshots);
      else await executeDirectStart(next.composeId);
    } catch (e) {
      setError(explain(e));
    } finally {
      startInFlightRef.current = false;
      setBusy(false);
    }
  }

  function abandonDraft() {
    const active = draftRef.current;
    if (active) clearComposeDraft(active.composeId);
    rememberDraft(null);
    setFiles([]);
    setText("");
    setTitle("");
    setDomain("");
    setScene("");
    setScope("");
    setResearch(true);
    setCallBudget(null);
    setConflicts(null);
    setError("");
    setDraftNotice("草稿已从本页移除；已创建的任务和已上传资料仍保留。");
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  function applyPolishResponse(value: unknown) {
    if (!value || typeof value !== "object") return;
    const result = value as { polished_prompt?: unknown; pending_decisions?: unknown; warnings?: unknown };
    if (typeof result.polished_prompt !== "string") return;
    const pending = Array.isArray(result.pending_decisions)
      ? result.pending_decisions.filter((x): x is string => typeof x === "string")
      : Array.isArray(result.warnings)
        ? result.warnings.filter((x): x is string => typeof x === "string")
        : [];
    setText(result.polished_prompt);
    setPendingDecisions(pending.map(pendingPlaceholder));
  }

  async function polishRequirement() {
    const rawInput = text.trim();
    if (!rawInput || polishing || polishReceipts.isBlocked("prompt_polish")) return;
    const key = `polish:${await sha256Hex(rawInput)}`;
    setPolishing(true);
    setPendingDecisions([]);
    polishReceipts.begin("prompt_polish", key, null);
    try {
      const result = await act<PolishResponse>(
        "POST", "/prompt-polish", { raw_input: rawInput },
        { kind: "prompt_polish", taskId: null, expectedRevision: null, key },
      );
      polishReceipts.markCompleted("prompt_polish", key, result, null);
      applyPolishResponse(result);
    } catch (e) {
      if (isUnknownActionOutcome(e)) {
        polishReceipts.markUnknown("prompt_polish", key, "润色结果未知，可能已经产生一次模型调用。", null);
      } else {
        polishReceipts.markFailed("prompt_polish", key, explain(e), null);
      }
    } finally {
      setPolishing(false);
    }
  }

  return (
    <>
      <div className="crumbs"><Link href="/">任务</Link><span aria-hidden="true">/</span><span aria-current="page">新建任务</span></div>
      <div className="page-head">
        <div>
          <h1 className="title">新建任务</h1>
        </div>
      </div>

      {capsError && <div className="banner banner-danger" role="alert" style={{ marginBottom: 16 }}><div><b>无法读取后端能力。</b> {capsError}</div></div>}

      <form className="compose" onSubmit={(e) => { e.preventDefault(); if (canStart) void submitCompose(); }} style={{ display: "grid", gap: 20 }}>
        <div className="field">
          <label htmlFor="raw">需求</label>
          <textarea id="raw" value={text} onChange={(e) => { setText(e.target.value); setPendingDecisions([]); }} placeholder={trainingConversion ? "例如：用 Java 转换文件中的所有题目，每题 10 个测试点" : training ? "例如：用 C++ 生成 3 道由浅入深的数组训练题，每题 10 个测试点" : "可按需说明学习目标、学习时间、目标难度、输出模式、题型和题量，不必逐项填写。"} />
          {pendingDecisions.length > 0 && (
            <div className="requirement-pending" role="note" aria-label="待裁决项">
              <ul>
                {pendingDecisions.map((item, index) => <li key={index}>{item}</li>)}
              </ul>
            </div>
          )}
          <div style={{ marginTop: 10 }}>
            <button type="button" className="btn" onClick={() => void polishRequirement()} disabled={training || !text.trim() || polishing || polishReceipts.isBlocked("prompt_polish") || busy} aria-busy={polishing}>
              {polishing ? "正在润色…" : "润色需求"}
            </button>
          </div>
          <div style={{ display: "grid", gap: 8, marginTop: 10 }}>
            {polishReceipts.entries.map((entry) => <ActionReceiptNotice key={`${entry.kind}:${entry.key}`} kind={entry.kind} state={entry.state} onCheck={() => void polishReceipts.check(entry.kind, entry.key)} onDismiss={() => polishReceipts.dismiss(entry.kind, entry.key)} />)}
          </div>
        </div>

        <details ref={advanced} className="disclosure panel panel-pad">
          <summary>自动匹配与高级选项</summary>
          <div style={{ display: "grid", gap: 16, marginTop: 12 }}>
            <p className="hint">不选就由后端根据原话自动匹配；这里的选择会被当作你的明确要求。</p>
            <div className="field">
              <label htmlFor="title">任务标题（可选）</label>
              <input id="title" type="text" value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="domain">学科</label>
              <select id="domain" value={domain} onChange={(e) => setDomain(e.target.value)}>
                <option value="">自动匹配</option>
                {caps?.taxonomy.map((t) => <option key={t.domain_key} value={t.domain_key}>{t.display_name}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="scene">模式</label>
              <select id="scene" value={training ? "training" : scene} onChange={(e) => setScene(e.target.value)}>
                <option value="">自动匹配</option>
                <option value="training">编程仿真训练</option>
                {scenes.map((s) => <option key={s} value={s}>{SCENE_TEXT[s] ?? s}</option>)}
              </select>
            </div>
            <div className="field" style={training ? { display: "none" } : undefined}>
              <label htmlFor="scope">学习范围</label>
              <select id="scope" value={scope} onChange={(e) => setScope(e.target.value as typeof scope)}>
                <option value="">根据需求自动判断</option>
                <option value="focused">小专题：一个方法或考点</option>
                <option value="system">大模块：完整学习体系</option>
              </select>
              <p className="hint">你的明确选择优先。模板约束排版，内容仍由需求与材料决定。</p>
            </div>
            <div className="field">
              <label htmlFor="files">{training ? "上传已有题目（可选）" : "参考资料（可选）"}</label>
              <input ref={fileInputRef} id="files" type="file" multiple disabled={!materialsReady || busy} accept={".txt,.md,.markdown,.csv,.pdf,.docx,.pptx,.epub" + (training ? ",.jpg,.jpeg,.png,.webp" : "")} onChange={(e) => { const incoming = Array.from(e.target.files ?? []); setFiles((current) => [...current, ...incoming]); if (fileInputRef.current) fileInputRef.current.value = ""; }} />
              {training && <p className="hint">{trainingConversion ? "当前任务将转换已上传的题目。" : "填写需求可生成新题，上传题目照片或文件可转换已有题目。"}</p>}
              {!materialsReady && <p className="hint">资料上传暂不可用：{caps?.materials.resource_policy_reason ?? "资源策略尚未确认"}。仍可创建无资料任务。</p>}
              <p className="hint">
                支持 txt、md、csv、带文字层的 pdf、docx、pptx、epub；扫描件和旧版 doc/ppt 不支持。
                {files.length > 0 && <> 已选 {files.length} 个文件</>}
              </p>
              {files.length > 0 && (
                <ul style={{ margin: "8px 0 0", padding: 0, listStyle: "none", display: "grid", gap: 6 }}>
                  {files.map((file, index) => (
                    <li key={`${file.name}-${file.lastModified}-${index}`} style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{file.name}</span>
                      <button type="button" className="btn btn-sm" aria-label={`移除 ${file.name}`} onClick={() => { setFiles((current) => current.filter((_, i) => i !== index)); if (fileInputRef.current) fileInputRef.current.value = ""; }}>移除</button>
                    </li>
                  ))}
                </ul>
              )}
              {draft && draft.materials.length > 0 && (
                <ul data-testid="compose-material-progress" style={{ margin: "8px 0 0", padding: 0, listStyle: "none", display: "grid", gap: 4 }}>
                  {draft.materials.map((material) => (
                    <li key={material.hash} className="hint" style={{ display: "flex", justifyContent: "space-between", gap: 12 }}>
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{material.name}</span>
                      <span>{materialProgressLabel(material)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="field">
              <label htmlFor="call-budget">模型调用上限</label>
              <input id="call-budget" type="number" min={minimumCalls} step={1} placeholder="不限" value={callBudget === null ? "" : callBudget} onChange={(e) => setCallBudget(Number.isNaN(e.target.valueAsNumber) ? null : e.target.valueAsNumber)} />
              <p className="hint">{training ? (trainingConversion ? "转换和检查至少需要 2 次调用。" : "规划、生成和检查至少需要 3 次调用。") : "理解、研究、生成、检查和优化共用此上限；留空表示不限。若设置上限，预算耗尽会停止并保留最佳草稿；无进展、取消和未知回执仍受保护。"}</p>
            </div>
            <div className="field">
              {!training && <><label><input type="checkbox" checked={research} onChange={(e) => setResearch(e.target.checked)} /> 允许联网研究</label>
              <p className="hint">{research ? "优先使用当前任务材料和本地知识库；仅当本地证据不足时，才用公开主题检索外部来源。不会上传材料正文。" : "只使用当前任务材料和本地知识库，不发起外部研究请求；不会上传材料正文。"}</p></>}
            </div>
          </div>
        </details>

        {caps && !paidOk && (
          <p className="hint" role="note">无法开始：后端未开启真实模型调用；演示入口已下线，不会自动降级为演示。</p>
        )}

        {recoveryVisible && draft && (
          <div className="banner banner-warn" role="status" data-testid="compose-recovery">
            <div>
              <b>这份任务还没有完成，可以从草稿继续。</b>
              <p style={{ marginTop: 6 }}>
                任务：{draft.taskId ? "已创建" : "尚未创建"}；资料：已上传 {draftUploadedCount} / {draft.materials.length}；下一步：{missingStepLabel(draft)}。
              </p>
              {draftMissingFiles > 0 && (
                <p className="hint">刷新后浏览器不会保留原文件内容。继续前请重新选择待续传文件；已上传资料会按内容 hash 跳过。</p>
              )}
              {draft.lastError && <p className="hint" style={{ marginTop: 6 }}>{draft.lastError}</p>}
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
                <button type="button" className="btn btn-primary" onClick={() => void resumeDraft()} disabled={busy}>继续此草稿</button>
                {draft.taskId && <Link className="btn" href={`/tasks/${draft.taskId}`}>查看任务</Link>}
                <button type="button" className="btn" onClick={abandonDraft} disabled={busy}>弃用草稿</button>
              </div>
            </div>
          </div>
        )}

        {draftNotice && <div className="banner banner-info" role="status">{draftNotice}</div>}

        {conflicts && (
          <div className="banner banner-warn" role="alert">
            <div>
              <b>开始前需要你确认：</b>
              <ul style={{ marginTop: 6 }}>
                {conflicts.list.map((c, i) => <li key={i}>{conflictText(c)}</li>)}
              </ul>
              <p style={{ marginTop: 6 }}>请在上面的“自动匹配与高级选项”里明确选择模式后再继续。任务 <Link href={`/tasks/${conflicts.taskId}`}>已保存为草稿</Link>。</p>
            </div>
          </div>
        )}

        {error && (
          <div className="banner banner-danger" role="alert">
            <div>{error}</div>
          </div>
        )}
        <div style={{ display: "grid", gap: 8 }}>
          {startReceipts.entries.map((entry) => <ActionReceiptNotice key={`${entry.kind}:${entry.key}`} kind={entry.kind} state={entry.state} onCheck={() => void startReceipts.check(entry.kind, entry.key)} onDismiss={() => startReceipts.dismiss(entry.kind, entry.key)} />)}
        </div>

        <div style={{ display: "flex", gap: 12, alignItems: "center", flexWrap: "wrap" }}>
          <button className="btn btn-primary" type="submit" disabled={!canStart} aria-busy={busy}>{trainingConversion ? "开始转换" : "开始生成"}</button>
        </div>
      </form>
    </>
  );
}

export { ApiError };
