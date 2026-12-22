"use client";

import { createPortal } from "react-dom";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type CSSProperties, type PointerEvent } from "react";
import { ArrowLeft, BookOpen, Check, ChevronDown, ChevronLeft, ChevronRight, CircleCheck, CloudUpload, CodeXml, Columns2, Copy, FileText, History, ListTree, Maximize2, Minimize2, Moon, NotebookPen, Play, Plus, RotateCcw, Search, Settings2, SquareTerminal, Sun, Timer, X } from "lucide-react";
import Markdown from "react-markdown";
import math from "remark-math";
import gfm from "remark-gfm";
import katex from "rehype-katex";
import "katex/dist/katex.min.css";
import { ApiError, explain, get, post } from "@/lib/v2/client";
import Code from "./Code";
import s from "./studio.module.css";

type Problem = {
  title: string; statement: string; budget: number; checker?: string; notes?: string; starter?: string;
  fields?: { name:string; min:number; max:number; length?:string }[];
  samples: {input:string; output:string}[];
};
type Book = {language:string; problems:Problem[]; limit_unit?: "fuel"|"ms"};
type Row = {status:"ok"|"limit"|"wrong"|"error";steps:number;us:number;output?:string|string[];input?:string;expected?:string;diagnostic?:string};
type Evaluation = { status:"running" } | { status:"completed"; rows:Row[] };
type RecordItem = {date:string; result:string; ok:boolean; code:string};
const verdict = {ok:"通过",wrong:"答案错误",limit:"超出时间限制",error:"运行错误"};
const clock = (n:number) => [Math.floor(n/3600), Math.floor(n/60)%60,n%60].map(v=>String(v).padStart(2,"0")).join(":");
// A standalone $$…$$ line is a display formula, even when both delimiters share a line.
function displayMath(text: string) {
  let fence = "";
  return text.split("\n").map(line => {
    const delimiter = line.trim().match(/^```+|^~~~+/)?.[0];
    if (delimiter) {
      if (!fence) fence = delimiter;
      else if (delimiter.startsWith(fence)) fence = "";
      return line;
    }
    const formula = !fence && line.trim().match(/^\$\$(.+?)\$\$$/);
    return formula ? ["$$", formula[1], "$$"].join("\n") : line;
  }).join("\n");
}

function read<T,>(key:string, fallback:T):T {
  try { return JSON.parse(localStorage.getItem(key) ?? "null") ?? fallback; } catch { return fallback; }
}
function save(key:string, value:unknown) {
  try { localStorage.setItem(key,JSON.stringify(value)); return true; } catch { return false; }
}

export default function Studio({path}:{path:string}) {
  const [buttons,setButtons]=useState<HTMLDivElement|null>(null);
  const [book,setBook]=useState<Book>();
  const [error,setError]=useState("");
  const [index,setIndex]=useState(0);
  const [drawer,setDrawer]=useState(false);
  const [query,setQuery]=useState("");
  const [dark,setDark]=useState(true);
  const [busy,setBusy]=useState(false);
  const [passed,setPassed]=useState<number[]>([]);
  const [wide,setWide]=useState(false);
  const [settings,setSettings]=useState(false);
  const [font,setFont]=useState(15);
  const [seconds,setSeconds]=useState(0);
  const [timing,setTiming]=useState(false);
  const [mobile,setMobile]=useState(false);
  const [width,setWidth]=useState(43);
  const grid=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const controller=new AbortController();
    get<Book|Problem>(path,{signal:controller.signal}).then(data=>{
      const loaded="problems" in data ? data : {language:"Python · 整数子集",problems:[data]};
      setBook(loaded);
      setPassed(read(path+"/passed",[]));
      setDark(read("studio-dark",true));
      setFont(read("studio-font",15));
      const idx=Number(location.hash.slice(1))-1;
      if(Number.isInteger(idx)&&loaded.problems[idx]) setIndex(idx);
    }).catch(e=>{if(!controller.signal.aborted)setError(explain(e));});
    return ()=>controller.abort();
  },[path]);
  useEffect(()=>{
    if(!timing)return;
    const id=setInterval(()=>setSeconds(n=>n+1),1000);
    return ()=>clearInterval(id);
  },[timing]);
  useEffect(()=>{
    const escape=(e:KeyboardEvent)=>{if(e.key==="Escape"){setDrawer(false);setSettings(false);setWide(false);}};
    window.addEventListener("keydown",escape);
    return ()=>window.removeEventListener("keydown",escape);
  },[]);
  if(!book)return <div className={s.loading}><Link href="/">← 返回任务</Link><p>{error||"正在载入题目…"}</p></div>;
  const {problems,language,limit_unit}=book;
  function pick(i:number) {
    if(busy||!problems[i])return;
    setIndex(i);setDrawer(false);setMobile(false);setWide(false);setQuery("");setTiming(false);setSeconds(0);
    history.replaceState(null,"","#"+(i+1));
  }
  function mark() {
    if(!passed.includes(index)){
      const next=[...passed,index];setPassed(next);save(path+"/passed",next);
    }
  }
  return <main className={s.studio} data-dark={dark} data-wide={wide} data-mobile={mobile}
    style={{"--code-size":font+"px","--left":width+"%"} as CSSProperties}>
    <header className={s.bar}>
      <div className={s.group}>
        <Link title="退出训练" aria-label="退出训练" href="/"><ArrowLeft/></Link><i/>
        <button onClick={()=>setDrawer(true)}><ListTree/>题目目录</button>
        <button aria-label="上一题" disabled={busy||index===0} onClick={()=>pick(index-1)}><ChevronLeft/></button>
        <span>{index+1} / {problems.length}</span>
        <button aria-label="下一题" disabled={busy||index===problems.length-1} onClick={()=>pick(index+1)}><ChevronRight/></button>
      </div>
      <div ref={setButtons} className={s.actions}/>
      <div className={s.group}>
        <button onClick={()=>setTiming(x=>!x)} title={timing?"暂停计时":"开始计时"}><Timer/>{clock(seconds)}</button>
        <button title="计时归零" onClick={()=>{setTiming(false);setSeconds(0);}}><RotateCcw/></button><i/>
        <button title={dark?"浅色模式":"深色模式"} onClick={()=>{save("studio-dark",!dark);setDark(!dark);}}>{dark?<Sun/>:<Moon/>}</button>
        <button aria-label="编辑器设置" onClick={()=>setSettings(!settings)}><Settings2/></button>
        <button title={wide?"恢复分栏":"专注写代码"} onClick={()=>setWide(!wide)}>{wide?<Minimize2/>:<Maximize2/>}</button>
      </div>
      {settings&&<div className={s.settings}>
        <label>编辑器字号　{font}px<input type="range" min="12" max="22" value={font} onChange={e=>{setFont(+e.target.value);save("studio-font",+e.target.value);}}/></label>
        <button onClick={()=>{setWidth(43);setWide(false);setSettings(false);}}><Columns2/>恢复左右分栏</button>
        <p>运行　Ctrl + Enter</p><p>提交　Ctrl + Shift + Enter</p>
      </div>}
    </header>
    <nav className={s.mobile}><Link aria-label="返回任务" href="/"><ArrowLeft/></Link><button aria-pressed={!mobile} onClick={()=>setMobile(false)}><BookOpen/>题目</button><button aria-pressed={mobile} onClick={()=>setMobile(true)}><CodeXml/>代码</button></nav>
    <div ref={grid} className={s.grid}>
      <Question key={index} {...{buttons,path,index,language,busy,setBusy,mark,setMobile}} limitUnit={limit_unit} problem={problems[index]} dark={dark}
        done={passed.includes(index)} resize={e=>drag(e,grid.current!,false,setWidth)}/>
    </div>
    {drawer&&<div className={s.scrim} onClick={()=>setDrawer(false)}>
      <aside className={s.drawer} role="dialog" aria-label="题目目录" onClick={e=>e.stopPropagation()}>
        <div className={s.line}><b>题目目录</b><button aria-label="关闭目录" onClick={()=>setDrawer(false)}><X/></button></div>
        <p>已通过 {passed.length} / {problems.length}</p>
        <progress max={problems.length} value={passed.length}/>
        <label><Search/><input autoFocus placeholder="搜索题目" value={query} onChange={e=>setQuery(e.target.value)}/></label>
        {problems.map((p,i)=>p.title.includes(query)&&<button key={i} disabled={busy} aria-current={index===i} onClick={()=>pick(i)}>
          <span>{String(i+1).padStart(2,"0")}</span>{p.title}{passed.includes(i)&&<CircleCheck/>}</button>)}
        {!problems.some(p=>p.title.includes(query))&&<p>没有匹配的题目</p>}
      </aside></div>}
  </main>;
}

function drag(e:PointerEvent, el:HTMLElement, vertical:boolean, set:(n:number)=>void) {
  e.preventDefault();
  const r=el.getBoundingClientRect();
  const move=(ev:globalThis.PointerEvent)=>{
    const pos=vertical?(ev.clientY-r.top)/r.height:(ev.clientX-r.left)/r.width;
    set(Math.min(vertical?80:69,Math.max(vertical?26:25,pos*100)));
  };
  const end=()=>{window.removeEventListener("pointermove",move);window.removeEventListener("pointerup",end);window.removeEventListener("pointercancel",end);};
  window.addEventListener("pointermove",move);window.addEventListener("pointerup",end);window.addEventListener("pointercancel",end);
}

function Question({problem:p,buttons,path,index,language,limitUnit,dark,busy,setBusy,done,mark,resize,setMobile}:{
  buttons:HTMLDivElement|null; problem:Problem; path:string; index:number; language:string; dark:boolean; busy:boolean; setBusy:(b:boolean)=>void;
  limitUnit?: "fuel"|"ms";
  done:boolean; mark:()=>void; resize:(e:PointerEvent)=>void; setMobile:(v:boolean)=>void;
}) {
  const key=path+"/"+index;
  const stdio=!p.fields;
  const wallTime=limitUnit==="ms";
  const filename=language.startsWith("Java")?"Main.java":language.startsWith("C++")?"main.cpp":language==="C17"?"main.c":"main.py";
  const [initial,setInitial]=useState(()=>read(key,p.starter??""));
  const [code,setCode]=useState(initial);
  const [saved,setSaved]=useState(true);
  const [tab,setTab]=useState(0);
  const [notes,setNotes]=useState(()=>read(key+"/notes",""));
  const [records,setRecords]=useState<RecordItem[]>(()=>read(key+"/history",[]));
  const [example,setExample]=useState(0);
  const [custom,setCustom]=useState("");
  const [result,setResult]=useState(false);
  const [rows,setRows]=useState<Row[]>([]);
  const [active,setActive]=useState(0);
  const [error,setError]=useState("");
  const [action,setAction]=useState("run");
  const [height,setHeight]=useState(64);
  const [collapsed,setCollapsed]=useState(false);
  const [copied,setCopied]=useState(false);
  const [reset,setReset]=useState(false);
  const [revision,setRevision]=useState(0);
  const right=useRef<HTMLDivElement>(null);
  const request=useRef<AbortController|null>(null);
  useEffect(()=>()=>request.current?.abort(),[]);
  const own=example===p.samples.length;
  const count=rows.filter(r=>r.status==="ok").length;
  const selected=rows[active];
  const disabled=busy||!code.trim()||!p.budget;
  function change(value:string) {
    setSaved(save(key,value));setCode(value);
    if(!request.current){setRows([]);setError("");setResult(false);}
  }
  function replace(value:string) {
    setInitial(value);setRevision(n=>n+1);change(value);setReset(false);
  }
  const evaluate=useCallback(async (mode:"run"|"submit")=>{
    if(request.current||disabled||(own&&mode==="run"&&!custom.trim()))return;
    const controller=new AbortController();
    request.current=controller;
    const signal=controller.signal;
    setResult(true);setBusy(true);setError("");setAction(mode);setRows([]);setActive(0);setCollapsed(false);setMobile(true);
    try {
      const queue=path+"/evaluations";
      const {evaluation_id}=await post<{evaluation_id:string}>(queue,
        {code,action:mode,index,...(own&&mode==="run"?{custom}:{})},{signal});
      let state:Evaluation={status:"running"};
      while(state.status==="running"){
        await new Promise(resolve=>setTimeout(resolve,400));
        signal.throwIfAborted();
        state=await get<Evaluation>(queue+"/"+evaluation_id,{signal});
      }
      const data=state.rows;
      const first=data.findIndex(r=>r.status!=="ok");
      setRows(data);setActive(first<0?0:first);
      if(mode==="submit"){
        const item={code,ok:first<0,date:new Date().toLocaleString("zh-CN"),result:first<0?"通过":verdict[data[first].status]};
        const next=[item,...records].slice(0,20);
        setRecords(next);save(key+"/history",next);
        if(first<0)mark();
      }
    } catch(e) {
      if(signal.aborted)return;
      const detail=e instanceof ApiError?e.details.diagnostic:null;
      setError(explain(e)+(typeof detail==="string"?"\n"+detail:""));
    } finally {request.current=null;if(!signal.aborted)setBusy(false);}
  },[disabled,setBusy,setMobile,path,code,index,own,custom,records,mark,key]);
  useEffect(()=>{
    const run=(e:KeyboardEvent)=>{
      if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){e.preventDefault();void evaluate(e.shiftKey?"submit":"run");}
    };
    window.addEventListener("keydown",run);
    return ()=>window.removeEventListener("keydown",run);
  },[evaluate]);
  return <>
    {buttons&&createPortal(<>
      <button title="运行样例 (Ctrl + Enter)" aria-label={own?"运行自定义用例":"运行样例"} disabled={disabled||(own&&!custom.trim())} onClick={()=>evaluate("run")}><Play fill="currentColor"/>运行</button>
      <button title="提交 (Ctrl + Shift + Enter)" disabled={disabled} onClick={()=>evaluate("submit")}><CloudUpload/>提交</button>
    </>,buttons)}
    <section className={s.paper}>
      <div className={s.tabs}>
        <button aria-pressed={tab===0} onClick={()=>setTab(0)}><FileText/>题目描述</button>
        <button aria-pressed={tab===1} onClick={()=>setTab(1)}><NotebookPen/>笔记</button>
        <button aria-pressed={tab===2} onClick={()=>setTab(2)}><History/>提交记录</button>
      </div>
      {tab===0?<article>
        <div className={s.line}><h1>{index+1}. {p.title.replace(/^(?:题\s*)?\d+[.、\s]+/,"")}</h1>{done&&<CircleCheck className={s.ok}/>}</div>
        <div className={s.meta}><span>{language}</span><span>{stdio?"标准输入输出":"变量输入"}</span>
          {!!p.budget&&<details><summary>执行限制</summary><p>每点上限 {p.budget.toLocaleString()} {wallTime?"毫秒（含容器启动）":stdio?"Wasm 指令燃料单位":"仿真步"}。{p.checker==="float"?"浮点绝对或相对误差不超过 10⁻⁶。":"按空白分隔，逐项比对。"}</p></details>}
        </div>
        <Markdown remarkPlugins={[gfm,math]} rehypePlugins={[[katex,{strict:false,trust:false}]]}
          components={{img:()=>null,a:({children})=><span>{children}</span>}}>{displayMath(p.statement)}</Markdown>
        {p.notes&&<blockquote><b>仿真约定</b><Markdown remarkPlugins={[math]} rehypePlugins={[[katex,{trust:false}]]} components={{img:()=>null,a:({children})=><span>{children}</span>}}>{p.notes}</Markdown></blockquote>}
        {p.fields&&<><h3>已绑定输入</h3>{p.fields.map(f=><p key={f.name}><code>{f.name}{f.length&&"["+f.length+"]"}</code>　{f.min} 至 {f.max}</p>)}
          <p>直接使用已绑定变量，使用 print 输出。支持 if、for、while、range、len、abs、min、max、sum 和整数运算。</p></>}
        {p.samples.map((sample,i)=><section key={i}><h3>示例 {i+1}</h3>
          <pre><b>输入</b>{"\n"}{sample.input}{"\n"}<b>输出</b>{"\n"}{sample.output}</pre>
        </section>)}
      </article>:tab===1?<textarea className={s.notes} value={notes} onChange={e=>{setNotes(e.target.value);save(key+"/notes",e.target.value);}} placeholder="记下这道题的思路…" aria-label="本题笔记"/>:
        <div className={s.history}>{!records.length&&<p>本题还没有提交记录</p>}{records.map((r,i)=><details key={i}>
          <summary><b className={r.ok?s.ok:s.fail}>{r.result}</b>　{r.date}</summary><pre>{r.code}</pre>
          <button disabled={busy} onClick={()=>{replace(r.code);setMobile(true);}}>载入这次代码</button></details>)}</div>}
    </section>
    <div className={s.vsplit} onPointerDown={resize}/>
    <div className={s.right} ref={right} style={{gridTemplateRows:collapsed?"1fr 8px 40px":height+"% 8px minmax(0,1fr)"}}>
      <section className={s.editor}>
        <div className={s.tabs}><b><CodeXml/>代码</b><span className={s.spacer}/>
          <button aria-label="复制代码" onClick={async()=>{await navigator.clipboard.writeText(code);setCopied(true);setTimeout(()=>setCopied(false),1300);}}>{copied?<Check/>:<Copy/>}</button>
          <button disabled={busy} title="重置代码" onClick={()=>setReset(!reset)}><RotateCcw/></button>
        </div>
        <div className={s.tools}><strong>{language}</strong><span>{filename}</span><span className={s.spacer}/>{saved?"已存本机":"未保存"}</div>
        {reset&&<div className={s.confirm}>恢复初始代码？<button onClick={()=>setReset(false)}>取消</button><button onClick={()=>replace(p.starter??"")}>恢复</button></div>}
        <div className={s.code}>
          <Code key={revision} {...{initial,language,dark,change}}/>
        </div>
      </section>
      <div className={s.hsplit} onPointerDown={e=>{setCollapsed(false);drag(e,right.current!,true,setHeight);}}/>
      <section className={s.console}>
        <div className={s.tabs}>
          <button aria-pressed={!result} onClick={()=>{setResult(false);setCollapsed(false);}}><SquareTerminal/>测试用例</button>
          <button aria-pressed={result} onClick={()=>{setResult(true);setCollapsed(false);}}><CircleCheck/>运行结果</button>
          <span className={s.spacer}/>
          <button aria-label={collapsed?"展开控制台":"折叠控制台"} onClick={()=>setCollapsed(!collapsed)}><ChevronDown style={{transform:collapsed?"rotate(180deg)":""}}/></button>
        </div>
        {!collapsed&&<div className={s.body} aria-live="polite">
          {!result?<><div className={s.cases}>
            {p.samples.map((_,i)=><button key={i} aria-pressed={example===i} onClick={()=>setExample(i)}>用例 {i+1}</button>)}
            {stdio&&<button aria-label="自定义用例" aria-pressed={own} onClick={()=>setExample(p.samples.length)}><Plus/>自定义</button>}
          </div>
          {own?<textarea aria-label="自定义输入" placeholder="输入一组符合题目格式的数据" value={custom} onChange={e=>setCustom(e.target.value)}/>:<>
            输入<pre>{p.samples[example]?.input}</pre>预期输出<pre>{p.samples[example]?.output}</pre></>}</>:
          busy?<p>正在评测…</p>:error?<pre className={s.fail} role="alert">{error}</pre>:!selected?<p>运行代码后，在这里查看结果。</p>:
          <><h3 className={count===rows.length?s.ok:s.fail}>{action==="submit"?"提交":"样例"}　<span>{count} / {rows.length} 通过</span></h3>
            <div className={s.cases}>{rows.map((r,i)=><button key={i} aria-pressed={active===i} onClick={()=>setActive(i)}>
              <span className={r.status==="ok"?s.ok:s.fail}>●</span> {i+1}</button>)}</div>
            <p>{verdict[selected.status]}　{selected.us.toLocaleString()} μs {wallTime?"":`　${selected.steps.toLocaleString()} / ${p.budget.toLocaleString()} ${stdio?"fuel":"步"}`}</p>
            {selected.diagnostic&&<pre>{selected.diagnostic}</pre>}
            {selected.output!==undefined&&<>输出<pre>{Array.isArray(selected.output)?selected.output.join(" "):selected.output||"空"}</pre>
              预期输出<pre>{selected.expected??p.samples[active]?.output}</pre></>}</>}
        </div>}
      </section>
    </div>
  </>;
}
