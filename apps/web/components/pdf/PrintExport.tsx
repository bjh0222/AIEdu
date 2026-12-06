"use client";

import { useEffect, useMemo, useState } from "react";
import Prose from "@/components/reader/Prose";

type VersionAsset = { original_ref?: string; blob_hash?: string | null };
type VersionReadShape = {
  content?: { units?: Array<{ assets?: VersionAsset[] }> };
};

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

export default function PrintExport({
  bundleId,
  fileId,
  artifactId,
  versionId,
}: {
  bundleId: string;
  fileId: string;
  artifactId: string;
  versionId: string;
}) {
  const [markdown, setMarkdown] = useState<string | null>(null);
  const [assets, setAssets] = useState<Map<string, string>>(() => new Map());
  const [error, setError] = useState("");

  useEffect(() => {
    document.documentElement.dataset.theme = "light";
    document.documentElement.dataset.serif = "1";
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      if (!bundleId || !fileId || !artifactId || !versionId) {
        throw new Error("PDF 导出缺少固定版本参数。");
      }
      const [markdownResponse, versionResponse] = await Promise.all([
        fetch(`/api/v2/export-sets/${encodeURIComponent(bundleId)}/files/${encodeURIComponent(fileId)}`, {
          credentials: "same-origin",
          cache: "no-store",
          signal: controller.signal,
        }),
        fetch(`/api/v2/artifacts/${encodeURIComponent(artifactId)}/versions/${encodeURIComponent(versionId)}`, {
          credentials: "same-origin",
          cache: "no-store",
          signal: controller.signal,
        }).catch(() => null),
      ]);
      if (!markdownResponse.ok) {
        throw new Error(`无法读取固定版本的导出正文（HTTP ${markdownResponse.status}）。`);
      }
      const text = await markdownResponse.text();
      if (controller.signal.aborted) return;
      setMarkdown(text);
      if (versionResponse?.ok) {
        const version = (await versionResponse.json()) as VersionReadShape;
        const next = new Map<string, string>();
        for (const unit of version.content?.units ?? []) {
          for (const asset of unit.assets ?? []) {
            if (asset.original_ref && asset.blob_hash) {
              next.set(asset.original_ref, `/api/v2/external-assets/${asset.blob_hash}`);
            }
          }
        }
        if (!controller.signal.aborted) setAssets(next);
      }
    }
    load().catch((reason: unknown) => {
      if (controller.signal.aborted) return;
      setError(reason instanceof Error ? reason.message : "无法准备 PDF 导出。");
    });
    return () => controller.abort();
  }, [artifactId, bundleId, fileId, versionId]);

  useEffect(() => {
    if (markdown === null) return;
    let cancelled = false;
    async function settle() {
      await document.fonts?.ready;
      const deadline = Date.now() + 30_000;
      while (!cancelled && Date.now() < deadline) {
        const pendingDiagram = document.querySelector('.mermaid-figure[aria-busy="true"]');
        const pendingImage = Array.from(document.images).some((image) => !image.complete);
        if (!pendingDiagram && !pendingImage) break;
        await sleep(100);
      }
      await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
      if (!cancelled) document.documentElement.dataset.pdfReady = "true";
    }
    settle().catch((reason: unknown) => {
      if (!cancelled) {
        document.documentElement.dataset.pdfError = reason instanceof Error ? reason.message : "PDF 页面准备失败。";
      }
    });
    return () => { cancelled = true; };
  }, [markdown]);

  useEffect(() => {
    if (error) document.documentElement.dataset.pdfError = error;
  }, [error]);

  const assetMap = useMemo(() => assets, [assets]);

  if (error) {
    return <main className="pdf-export-document pdf-export-error" role="alert"><p>{error}</p></main>;
  }
  if (markdown === null) {
    return <main className="pdf-export-document" aria-busy="true"><p>正在准备 PDF…</p></main>;
  }
  return (
    <main className="pdf-export-document">
      <Prose source={markdown} assets={assetMap} />
    </main>
  );
}