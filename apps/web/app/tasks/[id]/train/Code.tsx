"use client";

import { useEffect, useRef } from "react";
import { basicSetup } from "codemirror";
import { EditorState, Compartment } from "@codemirror/state";
import { EditorView } from "@codemirror/view";
import { oneDark } from "@codemirror/theme-one-dark";
import { cpp } from "@codemirror/lang-cpp";
import { python } from "@codemirror/lang-python";

type Props = { initial: string; language: string; dark: boolean; change: (value: string) => void };

export default function Code({ initial, language, dark, change }: Props) {
  const mount = useRef<HTMLDivElement>(null);
  const current = useRef<{view: EditorView; theme: Compartment} | null>(null);
  const handler = useRef(change);
  useEffect(() => { handler.current = change; }, [change]);
  useEffect(() => {
    const theme = new Compartment();
    const view = new EditorView({
      parent: mount.current!,
      state: EditorState.create({doc: initial, extensions: [
        basicSetup, language.startsWith("Python") ? python() : cpp(), theme.of([]),
        EditorView.contentAttributes.of({"aria-label":"代码",spellcheck:"false"}),
        EditorView.updateListener.of(update => {
          if (update.docChanged) handler.current(update.state.doc.toString());
        }),
      ]}),
    });
    current.current = {view,theme};
    return () => { current.current = null; view.destroy(); };
  }, [initial,language]);
  useEffect(() => {
    const editor = current.current;
    if (editor) editor.view.dispatch({effects:editor.theme.reconfigure(dark ? oneDark : [])});
  }, [dark,initial,language]);
  return <div ref={mount} style={{height:"100%",minHeight:0}} />;
}
