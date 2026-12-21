"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { explain, get, post } from "@/lib/v2/client";
import s from "./studio.module.css";

type Problem = {
  title: string; statement: string; budget: number;
  fields: { name: string; min: number; max: number; length?: string }[];
  samples: { input: string; output: string }[];
};
type Row = { status: "ok" | "limit" | "wrong" | "error"; steps: number; us: number; output?: string[] };
const labels = { ok: "通过", limit: "超过步数", wrong: "输出错误", error: "运行错误" };

export default function Studio({ path }: { path: string }) {
  const [problem, setProblem] = useState<Problem>();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [view, setView] = useState<"run" | "submit">("run");
  const [rows, setRows] = useState<Row[]>([]);
  const gutter = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    get<Problem>(path, { signal: controller.signal }).then(setProblem).catch(e => {
      if (!controller.signal.aborted) setError(explain(e));
    });
    return () => controller.abort();
  }, [path]);

  async function evaluate(action: "run" | "submit") {
    setView(action);
    setBusy(true);
    setError("");
    setRows([]);
    try { setRows(await post<Row[]>(path, { action, code })); }
    catch (e) { setError(explain(e)); }
    finally { setBusy(false); }
  }

  if (!problem) return <div className="page"><Link href="/">← 任务</Link><p>{error || "正在读取题目…"}</p></div>;
  const passed = rows.filter(row => row.status === "ok").length;
  const disabled = busy || !code.trim();
  return <main className={s.studio}>
    <header>
      <Link href="/">← 任务</Link><strong>编程仿真训练</strong>
      <button disabled={disabled} onClick={() => evaluate("run")}>▷ 运行样例</button>
      <button disabled={disabled} onClick={() => evaluate("submit")}>提交</button>
    </header>
    <div className={s.grid}>
      <article>
        <h1>{problem.title}</h1>
        <div className={s.statement}>{problem.statement}</div>
        <h2>已绑定的输入</h2>
        {problem.fields.map(f => <div key={f.name} className={s.field}>
          <code>{f.name}{f.length && `[${f.length}]`}</code> {f.min} 至 {f.max}
        </div>)}
        {problem.samples.map((sample,i) => <section key={i}>
          <h2>样例 {i+1}</h2>
          输入<pre>{sample.input}</pre>预期输出<pre>{sample.output}</pre>
        </section>)}
      </article>
      <div className={s.right}>
        <div className={s.editor}>
          <div><b>Python · 整数子集</b><span>每点 {problem.budget} 步</span></div>
          <details><summary>语法与计时</summary>
            直接使用题面中的变量，数组下标从 0 开始。用 print 输出整数，按顺序比较，忽略空白。
            支持赋值、if、for、while、单次比较、+ − * // %、range、len、abs、min、max、sum。禁止导入和文件操作。
            每条语句、表达式、for 迭代和聚合遍历元素各计一步。限额取参考解最大步数的两倍，实际耗时仅供参考。
          </details>
          <div className={s.source}>
            <pre aria-hidden ref={gutter}>{code.split("\n").map((_,i) => i+1).join("\n")}</pre>
            <textarea aria-label="代码" spellCheck={false} wrap="off" maxLength={4096} readOnly={busy}
              onScroll={e => { if (gutter.current) gutter.current.scrollTop = e.currentTarget.scrollTop; }}
              value={code} placeholder="# 使用已绑定的变量编写程序"
              onChange={e => { setCode(e.target.value); setRows([]); setError(""); }}
              onKeyDown={e => {
                if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && !disabled) {
                  e.preventDefault(); void evaluate("run");
                } else if (!busy && e.key === "Enter" && !e.shiftKey) {
                  const el = e.currentTarget;
                  const before = code.slice(0, el.selectionStart).split("\n").at(-1) ?? "";
                  const indent = (before.match(/^ */)?.[0] ?? "") + (before.trimEnd().endsWith(":") ? "    " : "");
                  if (indent && code.length + indent.length < 4096) {
                    e.preventDefault();
                    el.setRangeText("\n" + indent, el.selectionStart, el.selectionEnd, "end");
                    setCode(el.value);
                    setRows([]);
                    setError("");
                  }
                }
              }} />
          </div>
        </div>
        <section className={s.results} aria-live="polite">
          <b>{view === "run" ? "样例" : "提交"}结果</b>
          {busy ? <p>评测中…</p> : error ? <p role="alert">{error}</p> : !rows.length ?
            <p>运行样例检查输出，提交后评测全部测试点。</p> :
            <><strong data-ok={passed===rows.length}>{passed} / {rows.length} 通过</strong>
              {rows.map((row,i) => <div key={i} className={s.row}>
                <span>#{i+1}</span><b data-ok={row.status==="ok"}>{labels[row.status]}</b>
                <span>{row.steps} 步</span><span>{row.us} μs</span>
                {row.output && <code>输出 {row.output.join(" ") || "空"}　预期 {problem.samples[i]?.output}</code>}
              </div>)}</>}
        </section>
      </div>
    </div>
  </main>;
}
