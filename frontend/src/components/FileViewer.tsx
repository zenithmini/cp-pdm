"use client";

import { DownloadOutlined, ReloadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Space, Spin, Tag, Typography } from "antd";
import dayjs from "dayjs";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { api, CAD_STATUS, extOf, fileUrl, renditionUrl, type RenditionKind, type Version } from "@/lib/api";
import DownloadButton from "@/components/DownloadButton";
import { canEdit, useCurrentUser } from "@/lib/session";

const ModelViewer = dynamic(() => import("./ModelViewer"), { ssr: false });

const MODEL_EXT = ["step", "stp", "stl", "glb", "gltf"];
const IMAGE_EXT = ["png", "jpg", "jpeg", "gif", "bmp", "webp", "svg"];
const CAD_WORKER_EXT = ["sldprt", "sldasm", "slddrw", "dwg"];
const CAD_OTHER = ["ipt", "iam", "idw", "dxf"];

function PdfFrame({ url, page, title }: { url: string; page?: number; title: string }) {
  return <iframe src={page ? `${url}#page=${page}` : url} title={title} style={{ width: "100%", height: 720, border: 0 }} />;
}

function RetryButton({ docId, versionId, onChanged, size }: { docId: number; versionId: number; onChanged?: () => void; size?: "small" }) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(false);
  async function retry() {
    setBusy(true);
    try {
      await api(`/api/documents/${docId}/versions/${versionId}/cad/retry`, { method: "POST" });
      message.success("已排入轉檔");
      onChanged?.();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Button size={size} icon={<ReloadOutlined />} loading={busy} onClick={retry}>
      重新轉檔
    </Button>
  );
}

/** 原檔由 CAD Worker 轉出的預覽：工程圖／DWG 看 PDF，零件／組立看 STEP（或 STL） */
function RenditionView({
  docId,
  version,
  page,
  isAdmin,
  onChanged,
}: {
  docId: number;
  version: Version;
  page?: number;
  isAdmin: boolean;
  onChanged?: () => void;
}) {
  const user = useCurrentUser();
  const has = (k: RenditionKind) => version.renditions.includes(k);
  const kind: RenditionKind | null = has("pdf") ? "pdf" : has("step") ? "step" : has("stl") ? "stl" : has("png") ? "png" : null;
  if (!kind) return null;
  const url = renditionUrl(docId, version.id, kind);
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap>
        <Typography.Text type="secondary">
          由 CAD Worker 轉檔
          {version.cad?.finished_at ? `（${dayjs(version.cad.finished_at).format("YYYY-MM-DD HH:mm")}）` : ""}
        </Typography.Text>
        {version.renditions
          // STEP／STL 衍生檔與原檔一樣只開放工程師以上下載；PDF 會蓋浮水印（P13）
          .filter((k) => k === "pdf" || (k !== "png" && canEdit(user)))
          .map((k) => (
            <Button key={k} size="small" icon={<DownloadOutlined />} href={renditionUrl(docId, version.id, k, true)}>
              {k.toUpperCase()}
            </Button>
          ))}
        {canEdit(user) && (
          <Button size="small" type="primary" icon={<DownloadOutlined />} href={fileUrl(docId, version.id, "download")}>
            原檔
          </Button>
        )}
        {isAdmin && <RetryButton size="small" docId={docId} versionId={version.id} onChanged={onChanged} />}
        {version.cad && version.cad.status !== "done" && <Tag color={CAD_STATUS[version.cad.status].color}>{CAD_STATUS[version.cad.status].label}</Tag>}
      </Space>
      {version.cad?.notes.map((n) => (
        <Typography.Text key={n} type="secondary">
          {n}
        </Typography.Text>
      ))}
      {kind === "pdf" && <PdfFrame url={url} page={page} title={version.filename} />}
      {(kind === "step" || kind === "stl") && (
        <ModelViewer
          url={url}
          ext={kind}
          fallback={kind === "step" && has("stl") ? { url: renditionUrl(docId, version.id, "stl"), ext: "stl" } : undefined}
        />
      )}
      {kind === "png" && (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={url} alt={version.filename} style={{ maxWidth: "100%", maxHeight: 720 }} />
      )}
    </Space>
  );
}

function CadPending({
  docId,
  version,
  isAdmin,
  onChanged,
}: {
  docId: number;
  version: Version;
  isAdmin: boolean;
  onChanged?: () => void;
}) {
  const cad = version.cad;
  const active = cad?.status === "pending" || cad?.status === "running";

  // 轉檔中每 5 秒更新一次狀態
  useEffect(() => {
    if (!active || !onChanged) return;
    const t = setInterval(onChanged, 5000);
    return () => clearInterval(t);
  }, [active, onChanged]);

  const download = (
    <DownloadButton docId={docId} version={version} type="primary">
      下載原檔
    </DownloadButton>
  );
  const retryButton = isAdmin && <RetryButton docId={docId} versionId={version.id} onChanged={onChanged} />;

  if (!cad)
    return (
      <Alert
        type="info"
        showIcon
        message="還沒有預覽"
        description="這個 CAD 原檔還沒排入 CAD Worker 轉檔。"
        action={
          <Space direction="vertical">
            {download}
            {retryButton}
          </Space>
        }
      />
    );
  if (active)
    return (
      <Alert
        type="info"
        showIcon
        icon={<Spin size="small" />}
        message={
          <Space>
            <Tag color={CAD_STATUS[cad.status].color}>{CAD_STATUS[cad.status].label}</Tag>
            CAD Worker 正在產生預覽、BOM 與屬性
          </Space>
        }
        description={cad.attempts > 1 ? `第 ${cad.attempts} 次嘗試。${cad.error ? `上次失敗原因：${cad.error}` : ""}` : "完成後這裡會自動顯示預覽。"}
        action={download}
      />
    );
  return (
    <Alert
      type={cad.status === "failed" ? "error" : "warning"}
      showIcon
      message={cad.status === "failed" ? "轉檔失敗" : "CAD Worker 沒有產生預覽"}
      description={
        <>
          {cad.error && <div>{cad.error}</div>}
          {cad.notes.map((n) => (
            <div key={n}>{n}</div>
          ))}
          {!isAdmin && cad.status === "failed" && <div>請通知管理員檢查 CAD Worker。</div>}
        </>
      }
      action={
        <Space direction="vertical">
          {download}
          {retryButton}
        </Space>
      }
    />
  );
}

export default function FileViewer({
  docId,
  version,
  page,
  isAdmin = false,
  onChanged,
}: {
  docId: number;
  version: Version;
  page?: number;
  isAdmin?: boolean;
  onChanged?: () => void;
}) {
  const ext = extOf(version.filename);
  const url = fileUrl(docId, version.id, "preview");

  if (MODEL_EXT.includes(ext))
    return <ModelViewer url={url} ext={ext} geometryUrl={`/api/documents/${docId}/versions/${version.id}/geometry`} />;
  if (ext === "pdf") return <PdfFrame url={url} page={page} title={version.filename} />;
  if (IMAGE_EXT.includes(ext)) {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={url} alt={version.filename} style={{ maxWidth: "100%", maxHeight: 720 }} />;
  }
  if (CAD_WORKER_EXT.includes(ext)) {
    if (version.renditions?.length) return <RenditionView docId={docId} version={version} page={page} isAdmin={isAdmin} onChanged={onChanged} />;
    return <CadPending docId={docId} version={version} isAdmin={isAdmin} onChanged={onChanged} />;
  }

  return (
    <Alert
      type="info"
      showIcon
      message="這個格式目前無法線上檢視"
      description={
        CAD_OTHER.includes(ext)
          ? "Inventor、DXF 原檔目前沒有自動轉檔。請下載後用 CAD 軟體開啟，或另外上傳 STEP / PDF 版本。"
          : "請下載後用對應的軟體開啟。"
      }
      action={
        <DownloadButton docId={docId} version={version} type="primary" icon={false} />
      }
    />
  );
}
