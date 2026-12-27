"use client";

import { FileZipOutlined, FolderOutlined, HomeOutlined, InboxOutlined } from "@ant-design/icons";
import { Alert, App, Breadcrumb, List, Progress, Space, Tabs, Typography, Upload } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, formatSize } from "@/lib/api";
import { type LegacyImport, uploadBackup } from "@/lib/legacy";

interface Browse {
  available: boolean;
  path: string;
  dirs: string[];
  files: { name: string; size: number }[];
}

function NasPicker({ onPick, disabled }: { onPick: (path: string) => void; disabled: boolean }) {
  const [info, setInfo] = useState<Browse | null>(null);
  const [error, setError] = useState("");
  const go = useCallback((p: string) => {
    setError("");
    api<Browse>(`/api/legacy/browse?path=${encodeURIComponent(p)}`)
      .then(setInfo)
      .catch((e) => setError((e as Error).message));
  }, []);
  useEffect(() => go(""), [go]);
  if (info && !info.available)
    return (
      <Alert
        type="warning"
        showIcon
        message="主機還沒有掛載 NAS 匯入資料夾"
        description="請 IT 在 deploy/.env 設定 PDM_IMPORT_DIR，或改用「上傳檔案」。"
      />
    );
  const at = (name: string) => (info?.path ? `${info.path}/${name}` : name);
  const parts = info?.path ? info.path.split("/") : [];
  return (
    <div data-testid="legacy-nas">
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 8 }} />}
      <Breadcrumb
        style={{ marginBottom: 8 }}
        items={[
          { title: <a onClick={() => go("")}><HomeOutlined /> NAS</a> },
          ...parts.map((p, i) => ({ title: <a onClick={() => go(parts.slice(0, i + 1).join("/"))}>{p}</a> })),
        ]}
      />
      <List
        size="small"
        bordered
        loading={!info}
        style={{ maxHeight: 280, overflow: "auto" }}
        locale={{ emptyText: "這個資料夾裡沒有 ZIP 檔" }}
        dataSource={[...(info?.dirs ?? []).map((name) => ({ name, size: -1 })), ...(info?.files ?? [])]}
        renderItem={(f) => (
          <List.Item
            style={{ cursor: disabled ? "default" : "pointer" }}
            onClick={() => (f.size < 0 ? go(at(f.name)) : !disabled && onPick(at(f.name)))}
          >
            <Space>
              {f.size < 0 ? <FolderOutlined /> : <FileZipOutlined />}
              {f.name}
            </Space>
            {f.size >= 0 && <Typography.Text type="secondary">{formatSize(f.size)}</Typography.Text>}
          </List.Item>
        )}
      />
    </div>
  );
}

/** 選備份檔：上傳，或從 NAS 匯入資料夾選取。 */
export default function BackupSource({ purpose, maxMb, onDone }: { purpose: "import" | "check"; maxMb: number; onDone: (i: LegacyImport) => void }) {
  const { message } = App.useApp();
  const [pct, setPct] = useState<number | null>(null);
  const [picking, setPicking] = useState(false);

  async function upload(file: File) {
    if (!file.name.toLowerCase().endsWith(".zip")) {
      message.warning("請選擇舊系統「立即備份」產生的 ZIP 檔");
      return;
    }
    if (file.size > maxMb * 1024 * 1024) {
      message.warning(`檔案超過上傳上限 ${maxMb} MB，請改從 NAS 選取`);
      return;
    }
    setPct(0);
    try {
      onDone(await uploadBackup(file, purpose, setPct));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setPct(null);
    }
  }

  async function pick(path: string) {
    setPicking(true);
    try {
      const body = new FormData();
      body.append("purpose", purpose);
      body.append("path", path);
      onDone(await api<LegacyImport>("/api/legacy/imports", { method: "POST", body }));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setPicking(false);
    }
  }

  return (
    <Tabs
      size="small"
      items={[
        {
          key: "upload",
          label: "上傳檔案",
          children: (
            <>
              <Upload.Dragger
                accept=".zip"
                maxCount={1}
                showUploadList={false}
                disabled={pct !== null}
                customRequest={({ file }) => upload(file as File)}
                data-testid="legacy-upload"
              >
                <p className="ant-upload-drag-icon">
                  <InboxOutlined />
                </p>
                <p className="ant-upload-text">把備份檔拖到這裡，或點一下選取</p>
                <p className="ant-upload-hint">舊系統「立即備份」產生的 CAMPOWER-日期.zip，上限 {maxMb} MB</p>
              </Upload.Dragger>
              {pct !== null && <Progress percent={pct} status="active" format={(p) => (p === 100 ? "讀取中" : `${p}%`)} style={{ marginTop: 12 }} />}
            </>
          ),
        },
        { key: "nas", label: "從 NAS 選取", children: <NasPicker onPick={pick} disabled={picking} /> },
      ]}
    />
  );
}
