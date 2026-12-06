import type { NextConfig } from "next";

// 旧 1.0 地址的兼容映射：不携带也不猜测旧 ID，统一落到只读兼容页（AT-14）。
const legacyRedirects = [
  { source: "/goals", destination: "/legacy/goals" },
  { source: "/goals/:path*", destination: "/legacy/goals" },
  { source: "/tutorials/:path*", destination: "/legacy/tutorials" },
  { source: "/knowledge", destination: "/legacy/concepts" },
  { source: "/proposition", destination: "/library?tab=knowledge" },
  { source: "/training", destination: "/legacy/practice" },
];

const nextConfig: NextConfig = {
  serverExternalPackages: ["playwright-core"],
  distDir: process.env.AIEDU_NEXT_DIST_DIR || ".next",
  cacheComponents: true,
  partialPrefetching: true,
  experimental: { proxyTimeout: 3_600_000 },
  allowedDevOrigins: ["127.0.0.1", "localhost"],
  // 关闭 dev 指示器悬浮层：它会覆盖左下角外链/导航的点击命中区（2026-11-22 轮3）。
  devIndicators: false,
  async redirects() {
    return legacyRedirects.map((r) => ({ ...r, permanent: false }));
  },
  // 浏览器只访问同源 /api/*，由 Next 服务端转发到本机 v2 后端（默认 127.0.0.1:8010）。
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: `${process.env.API_BACKEND_URL ?? "http://127.0.0.1:8010"}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
