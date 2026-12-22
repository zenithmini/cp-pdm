"use client";

import { PushpinOutlined } from "@ant-design/icons";
import { App, Checkbox, Input, Modal, Select, Space, Typography } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import MarkupList, { type ListFilter } from "@/components/MarkupList";
import type { ViewerProps } from "@/components/MarkupViewer";
import ModelViewer from "@/components/ModelViewer";
import { api, type Markup, type MarkupCounts, type MarkupGeometry, type ModelInfo } from "@/lib/api";
import type { Pick, Viewer3D } from "@/lib/viewer3d";

const PIN_COLOR: Record<string, string> = { open: "#e5484d", answered: "#f08c00", closed: "#2f9e44", rejected: "#8c8c8c" };

/** 3D 標註：在模型表面放圖釘並寫意見，沿用審查意見的回覆與結案流程（P94） */
export default function Markups3D({
  docId,
  versions,
  versionId,
  onVersion,
  reviewId,
  canAdd,
  onChanged,
  height = 680,
  model,
  initialComment = "",
}: ViewerProps & { model: ModelInfo; initialComment?: string }) {
  const { message } = App.useApp();
  const [items, setItems] = useState<Markup[]>([]);
  const [serverCanAdd, setServerCanAdd] = useState(false);
  const [filter, setFilter] = useState<ListFilter>("unresolved");
  const [selected, setSelected] = useState<number | null>(null);
  const [showOther, setShowOther] = useState(false);
  const [pending, setPending] = useState<MarkupGeometry | null>(null);
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [viewer, setViewer] = useState<Viewer3D | null>(null);
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const allowed = reviewId !== undefined ? !!canAdd : serverCanAdd;

  const load = useCallback(async () => {
    if (reviewId !== undefined) {
      const r = await api<{ items: Markup[]; counts: MarkupCounts }>(`/api/reviews/${reviewId}/markups`);
      setItems(r.items.filter((m) => m.document_id === docId));
      changed.current?.(r.counts);
    } else {
      const r = await api<{ items: Markup[]; counts: MarkupCounts; can_add: boolean }>(`/api/documents/${docId}/markups`);
      setItems(r.items);
      setServerCanAdd(r.can_add);
      changed.current?.(r.counts);
    }
  }, [docId, reviewId]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  const numbers = useMemo(() => new Map(items.map((m, i) => [m.id, i + 1])), [items]);
  const pins = useMemo(
    () =>
      items.filter(
        (m) =>
          m.kind === "pin3d" &&
          m.geometry.p &&
          (m.version.id === versionId || showOther) &&
          (filter === "all" || (filter === "unresolved" ? m.status === "open" || m.status === "answered" : m.status === "closed" || m.status === "rejected") || m.id === selected),
      ),
    [items, versionId, showOther, filter, selected],
  );

  // 圖釘
  useEffect(() => {
    if (!viewer) return;
    viewer.clear("pin");
    for (const m of pins) {
      const el = document.createElement("div");
      el.className = "m3-pin" + (m.id === selected ? " active" : "");
      el.style.background = PIN_COLOR[m.status];
      if (m.version.id !== versionId) el.style.opacity = "0.6";
      el.textContent = String(numbers.get(m.id) ?? "");
      el.title = m.comment.slice(0, 80);
      el.dataset.testid = `m3-pin-${m.id}`;
      el.addEventListener("pointerdown", (e) => e.stopPropagation());
      el.addEventListener("pointerup", (e) => e.stopPropagation());
      el.addEventListener("click", () => setSelected(m.id));
      viewer.label(new THREE.Vector3(...(m.geometry.p as [number, number, number])), el, "pin");
    }
    if (pending?.p) {
      const el = document.createElement("div");
      el.className = "m3-pin active";
      el.style.background = "#1677ff";
      el.textContent = "+";
      viewer.label(new THREE.Vector3(...(pending.p as [number, number, number])), el, "pin");
    }
  }, [viewer, pins, selected, numbers, versionId, pending]);

  function focus(m: Markup) {
    setSelected(m.id);
    if (m.version.id !== versionId) {
      if (versions.some((v) => v.id === m.version.id) && reviewId === undefined) onVersion(m.version.id);
      else setShowOther(true);
    }
    const g = m.geometry;
    if (viewer && g.view) viewer.setView(g.view);
    else if (viewer && g.p) viewer.focus(new THREE.Vector3(...(g.p as [number, number, number])));
  }

  function onPick(p: Pick, v: Viewer3D) {
    const r = (x: THREE.Vector3) => [x.x, x.y, x.z].map((n) => Math.round(n * 1e4) / 1e4);
    setComment(initialComment);
    setPending({ p: r(p.point), n: p.normal ? r(p.normal) : undefined, view: v.getView(), part: p.part });
  }

  async function save() {
    if (!pending) return;
    if (!comment.trim()) {
      message.warning("請填寫意見內容");
      return;
    }
    setSaving(true);
    try {
      const m = await api<Markup>(`/api/documents/${docId}/markups`, {
        method: "POST",
        json: { version_id: versionId, review_id: reviewId ?? null, kind: "pin3d", geometry: pending, comment },
      });
      setPending(null);
      setSelected(m.id);
      if (filter === "resolved") setFilter("unresolved");
      await load();
      message.success("已加入審查意見");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div style={{ display: "flex", gap: 12, alignItems: "stretch" }} data-testid="m3-markups">
      <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 8 }}>
        <Space wrap>
          {versions.length > 1 && reviewId === undefined && (
            <Select
              aria-label="版本"
              style={{ width: 120 }}
              value={versionId}
              onChange={onVersion}
              options={versions.map((v) => ({ value: v.id, label: v.label }))}
            />
          )}
          <Checkbox checked={showOther} onChange={(e) => setShowOther(e.target.checked)}>
            疊上其他版本的標註
          </Checkbox>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            3D 模型・點清單項目會回到當時的視角
          </Typography.Text>
        </Space>
        <ModelViewer
          url={model.url!}
          ext={model.ext!}
          fallback={model.fallback}
          height={height - 40}
          onReady={setViewer}
          tool={
            allowed
              ? { key: "pin", label: "標註", icon: <PushpinOutlined />, hint: "在模型表面點一下放圖釘，再填寫意見；可先用剖面或組立樹露出內部零件", onPick }
              : undefined
          }
        />
      </div>
      <div style={{ width: 340, flexShrink: 0, height: height + 40, overflow: "auto" }}>
        <MarkupList
          items={items}
          numbers={numbers}
          currentVersionId={versionId}
          selectedId={selected}
          filter={filter}
          onFilter={setFilter}
          onSelect={focus}
          onChanged={() => load().catch((e) => message.error(e.message))}
        />
      </div>
      <Modal
        title="新增 3D 審查意見"
        open={!!pending}
        onOk={save}
        okText="加入"
        okButtonProps={{ id: "m3-pin-save" }}
        confirmLoading={saving}
        onCancel={() => setPending(null)}
        destroyOnHidden
      >
        <Typography.Paragraph type="secondary">
          3D{pending?.part ? `・${pending.part}` : ""}
          {reviewId === undefined ? "" : "・會列入審核單的意見清單"}
        </Typography.Paragraph>
        <Input.TextArea
          aria-label="意見內容"
          rows={4}
          autoFocus
          maxLength={2000}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder="例：滾子與凸輪間隙看起來太小，請確認預壓"
        />
      </Modal>
    </div>
  );
}
