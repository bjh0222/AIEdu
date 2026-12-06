export type ReaderAsset = {
  path: string;
  mime: string;
  bytes: Uint8Array;
};

export class ReaderAssetUrls {
  private readonly urls = new Map<string, string>();

  resolve(path: string | undefined): string | undefined {
    if (!path) return undefined;
    let normalized = path;
    try { normalized = decodeURIComponent(path); } catch { return undefined; }
    normalized = normalized.replace(/^\.\//, "").replace(/\\/g, "/");
    const direct = this.urls.get(normalized);
    if (direct) return direct;
    for (const [key, url] of this.urls) {
      if (key.endsWith(`/${normalized}`)) return url;
    }
    return undefined;
  }

  register(assets: readonly ReaderAsset[]): void {
    this.clear();
    for (const asset of assets) {
      const blob = new Blob([asset.bytes as unknown as BlobPart], { type: asset.mime || "application/octet-stream" });
      this.urls.set(asset.path, URL.createObjectURL(blob));
    }
  }

  clear(): void {
    for (const url of this.urls.values()) URL.revokeObjectURL(url);
    this.urls.clear();
  }
}
