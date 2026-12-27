"use client";

import Link from "next/link";
import { useMemo } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatSource, ChatTurn } from "@/lib/api";

type Node = { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: Node[] };
const CITE = /\[\d+(?:\s*[,，、]\s*\d+)*\]/;
const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** 把文字節點裡的 [1]、[2, 3] 換成出處連結，來源找不到的數字與型號換成標示。 */
function decorate(checks: ChatTurn["checks"]) {
  const words = [...checks].sort((a, b) => b.text.length - a.text.length).map((c) => esc(c.text));
  const re = new RegExp(`(${[CITE.source, ...words].join("|")})`, "g");
  const flagged = new Set(checks.map((c) => c.text));
  const visit = (node: Node) => {
    if (!node.children || node.tagName === "a") return;
    node.children = node.children.flatMap((c): Node[] => {
      if (c.type !== "text" || !c.value) {
        visit(c);
        return [c];
      }
      return c.value.split(re).filter(Boolean).map((x): Node => {
        if (flagged.has(x)) return { type: "element", tagName: "mark", properties: {}, children: [{ type: "text", value: x }] };
        if (/^\[[\d\s,，、]+\]$/.test(x)) return { type: "element", tagName: "sup", properties: { "data-cite": x.slice(1, -1) }, children: [] };
        return { type: "text", value: x };
      });
    });
  };
  return () => visit;
}

export default function ChatAnswer({ text, sources, checks = [], onCite }: {
  text: string;
  sources: ChatSource[];
  checks?: ChatTurn["checks"];
  onCite?: (n: number) => void;
}) {
  const plugin = useMemo(() => decorate(checks), [checks]);
  return (
    <div className="chat-answer" data-testid="chat-answer">
      <Markdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[plugin as never]}
        // 回答裡的外部連結與圖片可能是文件夾帶的，不載入也不提供點擊
        disallowedElements={["img", "a"]}
        unwrapDisallowed
        components={{
          mark: ({ children }) => (
            <mark title="參考資料裡找不到這個內容，請核對原文；換算或計算得到的數字也會標示" data-testid="chat-flag">
              {children}
            </mark>
          ),
          sup: ({ node }) =>
            String((node?.properties as Record<string, unknown>)?.["data-cite"] ?? "").split(/[,，、]/).map((x) => {
              const s = sources.find((y) => y.n === Number(x.trim()));
              return s ? (
                <sup key={x}>
                  <Link href={s.link} title={`${s.type_label} ${s.number} ${s.title}${s.page ? ` 第 ${s.page} 頁` : ""}`} onClick={() => onCite?.(s.n)}>
                    [{s.n}]
                  </Link>
                </sup>
              ) : (
                <sup key={x}>[{x}]</sup>
              );
            }),
        }}
      >
        {text}
      </Markdown>
    </div>
  );
}
