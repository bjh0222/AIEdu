export type PickedTextFile = {
  path: string;
  bytes: Uint8Array;
  lastModified?: number;
  stagedImportId?: string;
};

export type ExportFile = {
  path: string;
  bytes: Uint8Array;
};

type TauriInvoke = <T>(command: string, args?: Record<string, unknown>) => Promise<T>;

type NativeTreeEntry = {
  path: string;
  kind: "directory" | "markdown" | "image";
  bytes?: number;
  sha256?: string;
};

type NativePickOutcome = {
  cancelled: boolean;
  stagedImportId?: string | null;
  tree?: {
    entries: NativeTreeEntry[];
    displayName: string;
  } | null;
};

type NativeFilePayload = {
  path: string;
  encoding: "utf8" | "base64";
  content: string;
  mime: string;
};

type NativeExportOutcome = {
  cancelled: boolean;
  rootName: string;
  fileCount: number;
  totalBytes: number;
};

function tauriInvoke(): TauriInvoke | null {
  const internals = (globalThis as { __TAURI_INTERNALS__?: { invoke?: TauriInvoke } }).__TAURI_INTERNALS__;
  return internals?.invoke ?? null;
}

export function isTauriRuntime(): boolean {
  return Boolean(tauriInvoke());
}

function fileInput(mode: "files" | "folder"): Promise<File[]> {
  return new Promise((resolve) => {
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    input.accept = ".md,text/markdown,text/plain,image/*";
    if (mode === "folder") {
      input.setAttribute("webkitdirectory", "");
      input.setAttribute("directory", "");
    }
    let settled = false;
    const finish = (files: File[]) => {
      if (settled) return;
      settled = true;
      resolve(files);
    };
    input.addEventListener("change", () => finish(Array.from(input.files ?? [])), { once: true });
    input.addEventListener("cancel", () => finish([]), { once: true });
    input.click();
  });
}

function browserPath(file: File): string {
  return (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
}

async function readNativeStagedImport(outcome: NativePickOutcome): Promise<PickedTextFile[]> {
  if (outcome.cancelled) return [];
  const stagedImportId = outcome.stagedImportId?.trim();
  if (!stagedImportId || !outcome.tree) throw new Error("导入暂存区不可用");
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("原生导入接口不可用");
  const files: PickedTextFile[] = [];
  for (const entry of outcome.tree.entries) {
    if (entry.kind === "directory") continue;
    const payload = await invoke<NativeFilePayload>("read_import_file", {
      stagedImportId,
      relativePath: entry.path,
    });
    const bytes = payload.encoding === "base64"
      ? Uint8Array.from(atob(payload.content), (character) => character.charCodeAt(0))
      : new TextEncoder().encode(payload.content);
    files.push({ path: entry.path, bytes, stagedImportId });
  }
  return files;
}

export async function pickMarkdownFiles(): Promise<PickedTextFile[]> {
  const invoke = tauriInvoke();
  if (invoke) {
    const outcome = await invoke<NativePickOutcome>("pick_markdown_files", { multiple: true });
    return readNativeStagedImport(outcome);
  }
  const files = await fileInput("files");
  return Promise.all(files.map(async (file) => ({
    path: browserPath(file),
    bytes: new Uint8Array(await file.arrayBuffer()),
    lastModified: file.lastModified,
  })));
}

export async function pickMarkdownFolder(): Promise<PickedTextFile[]> {
  const invoke = tauriInvoke();
  if (invoke) {
    const outcome = await invoke<NativePickOutcome>("pick_library_folder");
    return readNativeStagedImport(outcome);
  }
  const files = await fileInput("folder");
  return Promise.all(files.map(async (file) => ({
    path: browserPath(file),
    bytes: new Uint8Array(await file.arrayBuffer()),
    lastModified: file.lastModified,
  })));
}

export async function commitPickedImport(files: readonly PickedTextFile[]): Promise<void> {
  const stagedImportId = files.find((file) => file.stagedImportId)?.stagedImportId;
  if (!stagedImportId) return;
  const invoke = tauriInvoke();
  if (!invoke) return;
  await invoke("commit_import", { stagedImportId });
}

export function safeExportRootName(value: string): string {
  const normalized = value
    .replace(/[\\/:*?"<>|\u0000-\u001f]/g, "-")
    .replace(/^\.+|\.+$/g, "")
    .trim();
  return normalized || "Reader";
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const stride = 0x8000;
  for (let index = 0; index < bytes.length; index += stride) {
    binary += String.fromCharCode(...bytes.subarray(index, index + stride));
  }
  return btoa(binary);
}

export async function exportMarkdownBundle(name: string, files: ExportFile[]): Promise<string> {
  const rootName = safeExportRootName(name);
  const invoke = tauriInvoke();
  if (invoke) {
    const outcome = await invoke<NativeExportOutcome>("write_markdown_export", {
      bundle: {
        schema: "aiedu.reader.markdown.export.v1",
        rootName,
        entries: files.map((file) => (
          file.path.toLowerCase().endsWith(".md")
            ? { path: file.path, encoding: "utf8", content: new TextDecoder("utf-8", { fatal: true }).decode(file.bytes) }
            : { path: file.path, encoding: "base64", content: bytesToBase64(file.bytes) }
        )),
      },
    });
    if (outcome.cancelled) return "已取消导出";
    return `已导出 ${outcome.fileCount} 个文件`;
  }
  if (files.length === 1) {
    const file = files[0];
    const blob = new Blob([file.bytes as unknown as BlobPart], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = file.path.split("/").at(-1) ?? `${name}.md`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return "Markdown 已导出";
  }
  if ("showDirectoryPicker" in window) {
    const handle = await (window as Window & {
      showDirectoryPicker: () => Promise<FileSystemDirectoryHandle>;
    }).showDirectoryPicker();
    const root = await handle.getDirectoryHandle(rootName, { create: true });
    for (const file of files) {
      const parts = file.path.split("/").filter(Boolean);
      let directory = root;
      for (const part of parts.slice(0, -1)) directory = await directory.getDirectoryHandle(part, { create: true });
      const handleFile = await directory.getFileHandle(parts.at(-1)!, { create: true });
      const writer = await handleFile.createWritable();
      await writer.write(file.bytes as unknown as BufferSource);
      await writer.close();
    }
    return `已导出到 ${rootName}`;
  }
  for (const file of files) {
    const blob = new Blob([file.bytes as unknown as BlobPart], {
      type: file.path.endsWith(".md") ? "text/markdown;charset=utf-8" : "application/octet-stream",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = file.path.split("/").at(-1) ?? `${name}.md`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return files.length === 1 ? "Markdown 已导出" : `已导出 ${files.length} 个文件`;
}

export async function printPdfExport(html: string, title: string): Promise<void> {
  const invoke = tauriInvoke();
  if (invoke) {
    await invoke("print_pdf_export", { html, title });
    return;
  }
  throw Object.assign(new Error("当前 web 预览不支持文字型 PDF；请在 Reader App 中使用。"), {
    code: "PDF_RENDER_UNAVAILABLE",
    stage: "pdf",
    retryable: false,
  });
}
export async function setKeepAwake(enabled: boolean): Promise<void> {
  const invoke = tauriInvoke();
  if (invoke) {
    await invoke("set_screen_awake", { enabled });
    return;
  }
  const wakeLock = (navigator as Navigator & {
    wakeLock?: { request: (type: "screen") => Promise<{ release: () => Promise<void> }> };
  }).wakeLock;
  const key = "__aieduReaderWakeLock";
  const holder = globalThis as typeof globalThis & { [key: string]: unknown };
  if (!enabled) {
    const lock = holder[key] as { release?: () => Promise<void> } | undefined;
    holder[key] = undefined;
    await lock?.release?.();
    return;
  }
  if (wakeLock?.request) holder[key] = await wakeLock.request("screen");
}

function historyBackFallback(handler: () => boolean): () => void {
  const onPop = () => {
    if (handler()) history.pushState({ readerInternal: true }, "", location.href);
  };
  history.pushState({ readerInternal: true }, "", location.href);
  window.addEventListener("popstate", onPop);
  return () => window.removeEventListener("popstate", onPop);
}

export async function onSystemBack(handler: () => boolean): Promise<() => void> {
  const invoke = tauriInvoke();
  if (invoke) {
    try {
      const { exit, onBackButtonPress } = await import("@tauri-apps/api/app");
      const listener = await onBackButtonPress(() => {
        if (handler()) return;
        void exit(0);
      });
      return () => { void listener.unregister(); };
    } catch {
      // iOS and host versions without the Android back API use WebView history.
    }
  }
  return historyBackFallback(handler);
}

export type NativeSyncStatus = {
  configured: boolean;
  serverUrl: string;
  deviceId: string;
  deviceName: string;
  ownerId: string;
  ownerDisplayName: string;
  lastSyncAt: string;
};

export type NativeSyncAsset = {
  blobHash: string;
  mime: string;
  sha256: string;
  encoding: "base64";
  content: string;
};

export type NativeSyncSnapshot = {
  notModified: boolean;
  etag: string;
  snapshot: Record<string, unknown> | null;
};

export async function readerSyncStatus(): Promise<NativeSyncStatus> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncStatus>("reader_sync_status");
}

export async function readerSyncLogin(serverUrl: string, code: string, deviceName: string): Promise<NativeSyncStatus> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncStatus>("reader_sync_login", { serverUrl, code, deviceName });
}

export async function readerSyncSnapshot(etag: string): Promise<NativeSyncSnapshot> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncSnapshot>("reader_sync_snapshot", { etag: etag || null });
}

export async function readerSyncAsset(blobHash: string): Promise<NativeSyncAsset> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncAsset>("reader_sync_asset", { blobHash });
}

export type NativeSyncMaterialText = {
  material_id: string;
  text: string;
  integrity: string;
  extract_status: string;
  sha256?: string | null;
  computed_sha256?: string;
  truncated?: boolean;
};

export type NativeSyncMaterialContent = {
  material_id: string;
  mime: string;
  sha256: string;
  integrity: string;
  encoding: "base64";
  content: string;
};

export async function readerSyncMaterialText(materialId: string): Promise<NativeSyncMaterialText> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncMaterialText>("reader_sync_material_text", { materialId });
}

export async function readerSyncMaterialContent(materialId: string): Promise<NativeSyncMaterialContent> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncMaterialContent>("reader_sync_material_content", { materialId });
}

export async function readerSyncLogout(): Promise<NativeSyncStatus> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncStatus>("reader_sync_logout");
}

export async function readerSyncForget(): Promise<NativeSyncStatus> {
  const invoke = tauriInvoke();
  if (!invoke) throw new Error("同步仅在 Reader App 内可用");
  return invoke<NativeSyncStatus>("reader_sync_forget");
}
