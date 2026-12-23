"use client";

import { Input, Tree, Typography } from "antd";
import type { DataNode } from "antd/es/tree";
import { useMemo, useState } from "react";
import type { PartNode } from "@/lib/viewer3d";

export function leafKeys(nodes: PartNode[]): string[] {
  return nodes.flatMap((n) => (n.children?.length ? leafKeys(n.children) : [n.key]));
}

function filterTree(nodes: PartNode[], q: string): PartNode[] {
  if (!q) return nodes;
  const out: PartNode[] = [];
  for (const n of nodes) {
    if (n.title.toLowerCase().includes(q)) out.push(n);
    else if (n.children) {
      const c = filterTree(n.children, q);
      if (c.length) out.push({ ...n, children: c });
    }
  }
  return out;
}

function toData(nodes: PartNode[]): DataNode[] {
  return nodes.map((n) => ({
    key: n.key,
    title: (
      <span data-testid="m3-tree-node">
        {n.title}
        {n.children?.length ? <Typography.Text type="secondary">（{n.count}）</Typography.Text> : null}
      </span>
    ),
    children: n.children?.length ? toData(n.children) : undefined,
  }));
}

/** 組立樹：勾選顯示／隱藏，點選高亮，雙擊只顯示該節點 */
export default function AssemblyTree({
  nodes,
  checked,
  selected,
  onCheck,
  onSelect,
  onIsolate,
}: {
  nodes: PartNode[];
  checked: string[];
  selected: string | null;
  onCheck: (keys: string[]) => void;
  onSelect: (key: string | null) => void;
  onIsolate: (key: string) => void;
}) {
  const [q, setQ] = useState("");
  const data = useMemo(() => toData(filterTree(nodes, q.trim().toLowerCase())), [nodes, q]);
  const total = useMemo(() => leafKeys(nodes).length, [nodes]);
  return (
    <div data-testid="m3-tree" style={{ display: "flex", flexDirection: "column", gap: 6, height: "100%" }}>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        共 {total} 個零件・勾選顯示，雙擊只看這個
      </Typography.Text>
      <Input.Search size="small" allowClear placeholder="搜尋零件名稱" onChange={(e) => setQ(e.target.value)} />
      <div style={{ flex: 1, overflow: "auto" }}>
        <Tree
          checkable
          blockNode
          defaultExpandAll={total <= 60}
          treeData={data}
          checkedKeys={checked}
          selectedKeys={selected ? [selected] : []}
          onCheck={(k) => onCheck((Array.isArray(k) ? k : k.checked).map(String))}
          onSelect={(k) => onSelect(k.length ? String(k[0]) : null)}
          onDoubleClick={(_, n) => onIsolate(String(n.key))}
        />
      </div>
    </div>
  );
}
