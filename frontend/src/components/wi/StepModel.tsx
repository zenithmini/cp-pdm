"use client";

import { AimOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Space, Tag, Typography } from "antd";
import dynamic from "next/dynamic";
import { useMemo, useRef, useState } from "react";
import type { WiModel, WiView3d } from "@/lib/api";
import type { CustomTool } from "@/components/ModelViewer";
import type { Viewer3D } from "@/lib/viewer3d";
import { pathTitle, shot, uploadShot, type StepImage } from "./shared";

const ModelViewer = dynamic(() => import("@/components/ModelViewer"), { ssr: false });

/** 設定一個步驟的 3D 畫面：組立樹決定顯示哪些零件、標記本步新裝零件，調好爆炸／剖面／視角後存檔並自動截圖 */
export default function StepModelModal({
  open,
  wiId,
  model,
  initial,
  inherited,
  title,
  onClose,
  onSave,
}: {
  open: boolean;
  wiId: number;
  model: WiModel;
  /** 本步已存的畫面；沒有時沿用上一步 */
  initial: WiView3d | null;
  /** initial 是沿用上一步的畫面（本步零件已清空） */
  inherited: boolean;
  title: string;
  onClose: () => void;
  onSave: (view: WiView3d, img: StepImage) => void;
}) {
  const { message } = App.useApp();
  const viewer = useRef<Viewer3D | null>(null);
  const [parts, setParts] = useState<string[]>(initial?.highlight ?? []);
  const [busy, setBusy] = useState(false);
  const state = useMemo(() => (initial && initial.pos.length ? initial : null), [initial]);

  const toggle = (path: string) => {
    setParts((ps) => {
      const next = ps.includes(path) ? ps.filter((p) => p !== path) : [...ps, path];
      viewer.current?.setStepParts(next);
      return next;
    });
  };
  const tool: CustomTool = {
    key: "mark",
    label: "標記本步零件",
    icon: <AimOutlined />,
    hint: "點零件加入或移除「本步新裝零件」（藍色）；要隱藏還沒裝的零件請用組立樹取消勾選",
    onPick: (p, v) => {
      const leaf = v.leafOf(p.mesh);
      if (leaf) toggle(v.pathOf(leaf));
    },
  };
  async function save() {
    const v = viewer.current;
    if (!v) return;
    setBusy(true);
    try {
      v.setStepParts(parts);
      const s = v.captureState();
      const img = await uploadShot(wiId, await shot(v));
      onSave({ ...s, section: s.section, highlight: parts }, img);
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      open={open}
      onCancel={onClose}
      width={1080}
      title={`3D 步驟畫面　${title}`}
      destroyOnClose
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={busy} onClick={save} id="wi-3d-save">
            存成本步畫面
          </Button>
        </Space>
      }
    >
      <Space direction="vertical" style={{ width: "100%" }} data-testid="wi-3d-editor">
        {model.stale && <Alert type="warning" showIcon message={`3D 畫面依 ${model.version.label} 版模型；文件已有新版，零件名稱不同時畫面可能對不上`} />}
        <Space wrap size={4}>
          <Typography.Text type="secondary">本步新裝零件：</Typography.Text>
          {parts.length === 0 && <Typography.Text type="secondary">（尚未標記，切到「標記本步零件」後點零件）</Typography.Text>}
          {parts.map((p) => (
            <Tag key={p} color="blue" closable onClose={() => toggle(p)} data-testid="wi-3d-part">
              {pathTitle(p)}
            </Tag>
          ))}
          {inherited && <Typography.Text type="secondary">（已沿用上一步的畫面）</Typography.Text>}
        </Space>
        <ModelViewer
          url={model.url}
          ext={model.ext}
          fallback={model.fallback}
          height={540}
          tool={tool}
          state={state}
          onReady={(v) => {
            viewer.current = v;
            v.setStepParts(parts);
          }}
        />
      </Space>
    </Modal>
  );
}
