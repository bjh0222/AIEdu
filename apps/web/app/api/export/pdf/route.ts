import { chromium, type Browser } from "playwright-core";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const FILE_ID = /^[a-z0-9_-]{1,64}$/i;
const MAX_TITLE = 500;

type PdfRequest = {
  bundle_id?: unknown;
  file_id?: unknown;
  artifact_id?: unknown;
  version_id?: unknown;
  title?: unknown;
};

function failure(status: number, code: string, message: string) {
  return Response.json({ code, message, retryable: status >= 500 }, { status });
}

function cleanTitle(value: unknown): string {
  return typeof value === "string" ? value.trim().slice(0, MAX_TITLE) : "";
}

function pdfPrintOrigin(requestUrl: string): URL {
  const configured = process.env.AIEDU_PDF_INTERNAL_ORIGIN?.trim();
  let parsed: URL;
  try {
    parsed = new URL(configured || requestUrl);
  } catch {
    throw new Error("PDF 打印地址必须是有效的 http/https 来源。");
  }
  if (!["http:", "https:"].includes(parsed.protocol) || parsed.username || parsed.password) {
    throw new Error("PDF 打印地址只能包含 http/https 来源，不能带凭据。");
  }
  // 显式配置必须是纯 origin；请求 URL 可能带 /api/export/pdf 等路径，只取 origin。
  if (configured && (parsed.pathname !== "/" || parsed.search || parsed.hash)) {
    throw new Error("AIEDU_PDF_INTERNAL_ORIGIN 不能带路径、查询或片段。");
  }
  const origin = new URL(parsed.origin);
  // Tailscale Serve rewrites the public HTTPS request to a loopback HTTP
  // listener while retaining X-Forwarded-Proto=https. Next reconstructs that
  // request as https://localhost:<port>; Chromium must navigate the actual
  // loopback listener over HTTP instead of speaking TLS to a plaintext port.
  const loopback = new Set(["localhost", "127.0.0.1", "::1", "[::1]"]);
  if (!configured && origin.protocol === "https:" && loopback.has(origin.hostname)) {
    origin.protocol = "http:";
  }
  return origin;
}

function cookiePairs(header: string | null): Array<{ name: string; value: string }> {
  if (!header) return [];
  return header.split(";").flatMap((part) => {
    const index = part.indexOf("=");
    if (index <= 0) return [];
    const name = part.slice(0, index).trim();
    const value = part.slice(index + 1).trim();
    return name && value ? [{ name, value }] : [];
  });
}

async function launchPdfBrowser(): Promise<Browser> {
  const args = ["--no-sandbox", "--disable-dev-shm-usage"];
  const explicit = process.env.AIEDU_PDF_BROWSER?.trim();
  if (explicit) {
    return chromium.launch({ headless: true, executablePath: explicit, args });
  }
  let lastError: unknown;
  for (const channel of ["msedge", "chrome"] as const) {
    try {
      return await chromium.launch({ channel, headless: true, args });
    } catch (error) {
      lastError = error;
    }
  }
  const detail = lastError instanceof Error ? lastError.message : "未找到可用的 Edge 或 Chrome";
  throw new Error(`PDF 导出需要本机 Edge 或 Chrome；也可用 AIEDU_PDF_BROWSER 指定浏览器路径。${detail}`);
}

export async function POST(request: Request) {
  let body: PdfRequest;
  try {
    body = (await request.json()) as PdfRequest;
  } catch {
    return failure(400, "PDF_REQUEST_INVALID", "PDF 导出请求不是有效 JSON。");
  }
  const bundleId = typeof body.bundle_id === "string" ? body.bundle_id : "";
  const fileId = typeof body.file_id === "string" ? body.file_id : "";
  const artifactId = typeof body.artifact_id === "string" ? body.artifact_id : "";
  const versionId = typeof body.version_id === "string" ? body.version_id : "";
  if (!UUID.test(bundleId) || !FILE_ID.test(fileId) || !UUID.test(artifactId) || !UUID.test(versionId)) {
    return failure(400, "PDF_BINDING_INVALID", "PDF 导出缺少有效的固定版本绑定。");
  }

  let printOrigin: URL;
  try {
    printOrigin = pdfPrintOrigin(request.url);
  } catch (error) {
    const message = error instanceof Error ? error.message : "PDF 打印地址无效。";
    return failure(500, "PDF_PRINT_ORIGIN_INVALID", message.slice(0, 1000));
  }
  const printUrl = new URL("/print/export", printOrigin);
  printUrl.searchParams.set("bundle", bundleId);
  printUrl.searchParams.set("file", fileId);
  printUrl.searchParams.set("artifact", artifactId);
  printUrl.searchParams.set("version", versionId);
  const title = cleanTitle(body.title);
  if (title) printUrl.searchParams.set("title", title);

  let browser: Browser | null = null;
  try {
    browser = await launchPdfBrowser();
    const cookieHeader = request.headers.get("cookie") ?? "";
    const context = await browser.newContext({
      locale: "zh-CN",
      timezoneId: "Asia/Shanghai",
      viewport: { width: 1100, height: 1400 },
      extraHTTPHeaders: cookieHeader ? { cookie: cookieHeader } : undefined,
    });
    const cookies = cookiePairs(cookieHeader);
    if (cookies.length) {
      await context.addCookies(cookies.map((cookie) => ({
        ...cookie,
        domain: printOrigin.hostname,
        path: "/",
        httpOnly: true,
        secure: printOrigin.protocol === "https:",
        sameSite: "Strict" as const,
      })));
    }
    const page = await context.newPage();
    await page.goto(printUrl.toString(), { waitUntil: "domcontentloaded", timeout: 30_000 });
    await page.waitForFunction(
      () => document.documentElement.dataset.pdfReady === "true" || Boolean(document.documentElement.dataset.pdfError),
      undefined,
      { timeout: 60_000 },
    );
    const renderError = await page.evaluate(() => document.documentElement.dataset.pdfError || "");
    if (renderError) {
      return failure(422, "PDF_RENDER_FAILED", renderError.slice(0, 1000));
    }
    await page.emulateMedia({ media: "print" });
    const pdf = await page.pdf({
      format: "A4",
      printBackground: true,
      preferCSSPageSize: true,
      tagged: true,
    });
    return new Response(new Uint8Array(pdf), {
      status: 200,
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": 'attachment; filename="aiedu-export.pdf"',
        "Cache-Control": "no-store",
      },
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : "PDF 导出失败。";
    return failure(500, "PDF_RENDER_FAILED", message.slice(0, 1000));
  } finally {
    if (browser) await browser.close().catch(() => undefined);
  }
}
