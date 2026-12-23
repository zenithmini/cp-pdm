"use client";

import { DeploymentUnitOutlined } from "@ant-design/icons";
import { Button, Modal, Typography } from "antd";
import dynamic from "next/dynamic";
import { useMemo, useState } from "react";
import type { WiModel, WiView3d } from "@/lib/api";
import { pathTitle } from "./shared";

const ModelViewer = dynamic(() => import("@/components/ModelViewer"), { ssr: false });

/** 唯讀的步驟 3D 畫面（文件頁發行版與平板組裝紀錄）：套用該步畫面，可以轉動、縮放 */
export default function Step3DButton({ model, view, title }: { model: WiModel | null; view: WiView3d | null; title: string }) {
  const [open, setOpen] = useState(false);
  const state = useMemo(() => (view && view.pos.length ? view : null), [view]);
  if (!model || !state) return null;
  return (
    <>
      <Button size="small" icon={<DeploymentUnitOutlined />} onClick={() => setOpen(true)} data-testid="wi-step-3d">
        3D
      </Button>
      <Modal open={open} onCancel={() => setOpen(false)} footer={null} width={960} title={`3D　${title}`} destroyOnClose>
        {state.highlight.length > 0 && (
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            藍色是本步安裝的零件：{state.highlight.map(pathTitle).join("、")}
          </Typography.Paragraph>
        )}
        <div data-testid="wi-step-3d-viewer">
          <ModelViewer url={model.url} ext={model.ext} fallback={model.fallback} height={520} state={state} />
        </div>
      </Modal>
    </>
  );
}
