import type { Metadata } from "next";
import PrintExport from "@/components/pdf/PrintExport";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  return Array.isArray(value) ? (value[0] ?? "") : (value ?? "");
}

export async function generateMetadata({ searchParams }: { searchParams: SearchParams }): Promise<Metadata> {
  const params = await searchParams;
  return {
    title: one(params.title) || "AI Edu 导出",
    robots: { index: false, follow: false },
  };
}

export default async function Page({ searchParams }: { searchParams: SearchParams }) {
  const params = await searchParams;
  return (
    <PrintExport
      bundleId={one(params.bundle)}
      fileId={one(params.file)}
      artifactId={one(params.artifact)}
      versionId={one(params.version)}
    />
  );
}