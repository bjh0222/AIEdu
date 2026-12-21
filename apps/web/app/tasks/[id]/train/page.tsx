import Studio from "./Studio";

export const metadata = { title: "编程仿真训练" };

export default async function Page({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ run?: string }>;
}) {
  const { id } = await params;
  const { run } = await searchParams;
  return <Studio key={run} path={`/tasks/${encodeURIComponent(id)}/training/${encodeURIComponent(run ?? "")}`} />;
}
