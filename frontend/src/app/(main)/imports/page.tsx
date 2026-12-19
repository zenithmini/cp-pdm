"use client";

import { CloudUploadOutlined, FolderOpenOutlined, FolderOutlined, HomeOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Breadcrumb, Button, Card, Empty, Form, Input, List, Modal, Radio, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, type ImportBatch, type ImportBrowse } from "@/lib/api";
import { fmtSize, IMPORT_STATUS } from "@/lib/imports";

/** 瀏覽主機掛載的 NAS 資料夾，選試點機種那一層。 */
function FolderBrowser({ value, onChange }: { value: string; onChange: (p: string, info: ImportBrowse) => void }) {
  const [info, setInfo] = useState<ImportBrowse | null>(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const go = useCallback(
    (p: string) => {
      setLoading(true);
      setErr("");
      api<ImportBrowse>(`/api/imports/browse?path=${encodeURIComponent(p)}`)
        .then((r) => {
          setInfo(r);
          onChange(r.path, r);
        })
        .catch((e) => setErr(e.message))
        .finally(() => setLoading(false));
    },
    [onChange],
  );
  useEffect(() => go(value), []); // eslint-disable-line react-hooks/exhaustive-deps
  if (info && !info.available)
    return (
      <Alert
        type="warning"
        showIcon
        message="主機還沒有掛載 NAS 圖面資料夾"
        description="請 IT 在 deploy/.env 設定 PDM_IMPORT_DIR（NAS 掛載在主機上的路徑）後執行 docker compose up -d；或改用「從電腦上傳資料夾」。"
      />
    );
  const parts = info?.path ? info.path.split("/") : [];
  return (
    <div data-testid="import-browser">
      {err && <Alert type="error" message={err} style={{ marginBottom: 8 }} />}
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
        loading={loading}
        style={{ maxHeight: 260, overflow: "auto" }}
        dataSource={info?.dirs ?? []}
        locale={{ emptyText: "沒有子資料夾" }}
        renderItem={(d) => (
          <List.Item style={{ cursor: "pointer" }} onClick={() => go(info?.path ? `${info.path}/${d}` : d)} data-testid={`import-dir-${d}`}>
            <Space>
              <FolderOutlined />
              {d}
            </Space>
          </List.Item>
        )}
      />
      {info && (
        <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }} data-testid="import-browse-summary">
          <FolderOpenOutlined /> 選取：/{info.path || "（NAS 根目錄）"}　共 {info.files}
          {info.truncated ? "+" : ""} 個檔案、{fmtSize(info.size)}
          {info.samples.length > 0 && <>　例：{info.samples.slice(0, 3).join("、")}</>}
        </Typography.Paragraph>
      )}
    </div>
  );
}

function NewBatchModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [form] = Form.useForm();
  const source = Form.useWatch("source", form);
  const [path, setPath] = useState("");
  const [info, setInfo] = useState<ImportBrowse | null>(null);
  const [saving, setSaving] = useState(false);
  const onPick = useCallback((p: string, i: ImportBrowse) => {
    setPath(p);
    setInfo(i);
  }, []);
  const save = async () => {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    if (v.source === "mount" && (!info?.available || !path)) {
      message.warning("請選擇要匯入的資料夾（例如試點機種那一層）");
      return;
    }
    setSaving(true);
    try {
      const b = await api<ImportBatch>("/api/imports", {
        method: "POST",
        json: { source: v.source, source_path: v.source === "mount" ? path : "", name: v.name || undefined },
      });
      router.push(`/imports/${b.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title="新增舊圖匯入"
      open={open}
      onCancel={onClose}
      onOk={save}
      okText="下一步"
      confirmLoading={saving}
      destroyOnHidden
      width={640}
      okButtonProps={{ "data-testid": "import-new-ok" } as never}
    >
      <Form form={form} layout="vertical" initialValues={{ source: "mount" }} preserve={false}>
        <Form.Item name="source" label="檔案來源">
          <Radio.Group
            data-testid="import-source"
            options={[
              { value: "mount", label: "NAS 資料夾（主機已掛載，建議）" },
              { value: "upload", label: "從電腦上傳資料夾" },
            ]}
          />
        </Form.Item>
        {source === "mount" ? (
          <Form.Item label="資料夾">
            <FolderBrowser value="" onChange={onPick} />
          </Form.Item>
        ) : (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="下一步選擇電腦上的資料夾上傳；適合零星補匯入，大量舊圖請用 NAS 資料夾"
          />
        )}
        <Form.Item name="name" label="批次名稱" extra={source === "mount" ? "留空時用資料夾名稱" : undefined}>
          <Input maxLength={200} placeholder="例：RT250 試點舊圖" data-testid="import-name" />
        </Form.Item>
      </Form>
    </Modal>
  );
}

export default function ImportsPage() {
  const { message } = App.useApp();
  const [list, setList] = useState<ImportBatch[] | null>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    api<ImportBatch[]>("/api/imports").then(setList).catch((e) => message.error(e.message));
  }, [message]);
  return (
    <Card
      title="舊圖匯入"
      extra={
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} data-testid="import-new">
          新增匯入
        </Button>
      }
    >
      <Typography.Paragraph type="secondary">
        把 NAS 上的舊圖（SolidWorks、DWG、STEP、PDF…）匯入 PDM：選資料夾 → 設定圖號規則並預覽、逐筆修正 → 背景匯入（同圖號依版次建立版本歷史）→
        自動補做縮圖、CAD 轉檔、內容索引、圖面檢查與料號 → 隨機抽查，結果寫回「上線驗收」。同一個檔案（同檔名、同內容）不會重複匯入，可以分批進行。
      </Typography.Paragraph>
      <Table<ImportBatch>
        rowKey="id"
        loading={!list}
        dataSource={list ?? []}
        pagination={false}
        data-testid="import-list"
        locale={{ emptyText: <Empty image={<CloudUploadOutlined style={{ fontSize: 48, color: "#bbb" }} />} description="還沒有匯入批次" /> }}
        columns={[
          { title: "批次", render: (_, b) => <Link href={`/imports/${b.id}`}>{b.name}</Link> },
          { title: "來源", render: (_, b) => (b.source === "mount" ? `NAS：/${b.source_path}` : "上傳") },
          { title: "狀態", width: 100, render: (_, b) => <Tag color={IMPORT_STATUS[b.status]?.color}>{IMPORT_STATUS[b.status]?.label}</Tag> },
          {
            title: "檔案",
            render: (_, b) =>
              b.counts.files ? (
                <Typography.Text type="secondary">
                  {b.counts.files} 個・已匯入 {b.counts.done}・跳過 {b.counts.skip}
                  {b.counts.error ? <Typography.Text type="danger">・失敗 {b.counts.error}</Typography.Text> : null}
                </Typography.Text>
              ) : (
                "—"
              ),
          },
          {
            title: "抽查",
            width: 110,
            render: (_, b) =>
              b.counts.sampled ? (
                <Tag color={b.counts.checked < b.counts.sampled ? "default" : b.counts.wrong ? "red" : "green"}>
                  {b.counts.checked}/{b.counts.sampled}
                  {b.counts.wrong ? `・錯 ${b.counts.wrong}` : ""}
                </Tag>
              ) : (
                "—"
              ),
          },
          { title: "建立", width: 160, render: (_, b) => `${b.created_by ?? ""} ${b.created_at?.slice(0, 10) ?? ""}` },
        ]}
      />
      <NewBatchModal open={open} onClose={() => setOpen(false)} />
    </Card>
  );
}
