"use client";

import { Alert, Button } from "antd";
import dynamic from "next/dynamic";
import { extOf, fileUrl, type Version } from "@/lib/api";

const ModelViewer = dynamic(() => import("./ModelViewer"), { ssr: false });

const MODEL_EXT = ["step", "stp", "stl", "glb", "gltf"];
const IMAGE_EXT = ["png", "jpg", "jpeg", "gif", "bmp", "webp", "svg"];
const CAD_NATIVE = ["sldprt", "sldasm", "slddrw", "ipt", "iam", "idw", "dwg", "dxf"];

export default function FileViewer({ docId, version, page }: { docId: number; version: Version; page?: number }) {
  const ext = extOf(version.filename);
  const url = fileUrl(docId, version.id, "preview");

  if (MODEL_EXT.includes(ext))
    return <ModelViewer url={url} ext={ext} geometryUrl={`/api/documents/${docId}/versions/${version.id}/geometry`} />;
  if (ext === "pdf") return <iframe src={page ? `${url}#page=${page}` : url} title={version.filename} style={{ width: "100%", height: 720, border: 0 }} />;
  if (IMAGE_EXT.includes(ext)) {
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={url} alt={version.filename} style={{ maxWidth: "100%", maxHeight: 720 }} />;
  }

  return (
    <Alert
      type="info"
      showIcon
      message="這個格式目前無法線上檢視"
      description={
        CAD_NATIVE.includes(ext)
          ? "SolidWorks、Inventor、DWG 原檔會在 P4 由 CAD 轉檔 Worker 自動轉出 PDF / glTF 預覽。目前請下載後用 CAD 軟體開啟，或另外上傳 STEP / PDF 版本。"
          : "請下載後用對應的軟體開啟。"
      }
      action={
        <Button href={fileUrl(docId, version.id, "download")} type="primary">
          下載
        </Button>
      }
    />
  );
}
