"use client";

import {
  CheckOutlined,
  CloseOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  ReloadOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Form,
  Image,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Progress,
  Row,
  Select,
  Space,
  Statistic,
  Steps,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  authUrl,
  type ImportBatch,
  type ImportRegexResult,
  type ImportRow,
  type Project,
} from "@/lib/api";
import { ACTION_TAG, fmtSize, IMPORT_STATUS, ROW_STATUS, TYPE_LABEL } from "@/lib/imports";

type RowsPage = { total: number; page: number; items: ImportRow[]; counts: ImportBatch["counts"] };

const stepOf = (s: ImportBatch["status"]) => (s === "draft" || s === "analyzing" ? 0 : s === "ready" ? 1 : 2);

// ---------------------------------------------------------------- 1. 來源與設定

function SettingsStep({ b, reload }: { b: ImportBatch; reload: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [projects, setProjects] = useState<Project[]>([]);
  const [tests, setTests] = useState<ImportRegexResult[]>([]);
  const [uploading, setUploading] = useState<{ done: number; total: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const regex = Form.useWatch("number_regex", form);
  const locked = b.status === "analyzing";

  useEffect(() => {
    api<Project[]>("/api/projects").then(setProjects).catch(() => undefined);
  }, []);
  useEffect(() => {
    form.setFieldsValue({
      name: b.name,
      project: b.project?.code ?? undefined,
      folder_as_project: b.folder_as_project,
      number_regex: b.number_regex,
      released: b.released,
    });
  }, [b.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const names = b.samples ?? [];
    if (!names.length) return setTests([]);
    const t = setTimeout(() => {
      api<ImportRegexResult[]>("/api/imports/regex-test", { method: "POST", json: { regex: regex ?? "", names } })
        .then(setTests)
        .catch(() => setTests([]));
    }, 300);
    return () => clearTimeout(t);
  }, [regex, b.samples]);

  const uploadFolder = async (list: FileList | null) => {
    if (!list?.length) return;
    const files = Array.from(list);
    // webkitRelativePath 第一段是所選資料夾本身，去掉後保留子資料夾結構
    const rel = (f: File) => (f as File & { webkitRelativePath: string }).webkitRelativePath.split("/").slice(1).join("/") || f.name;
    setUploading({ done: 0, total: files.length });
    try {
      for (let i = 0; i < files.length; i += 10) {
        const fd = new FormData();
        for (const f of files.slice(i, i + 10)) {
          fd.append("files", f);
          fd.append("paths", rel(f));
        }
        await api(`/api/imports/${b.id}/upload`, { method: "POST", body: fd });
        setUploading({ done: Math.min(i + 10, files.length), total: files.length });
      }
      message.success(`已上傳 ${files.length} 個檔案`);
      reload();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setUploading(null);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const analyze = async () => {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    const known = projects.find((p) => p.code === v.project);
    setBusy(true);
    try {
      await api(`/api/imports/${b.id}`, {
        method: "PUT",
        json: {
          name: v.name,
          project_id: known ? known.id : null,
          project_code: !known && v.project ? v.project : undefined,
          folder_as_project: v.folder_as_project,
          number_regex: v.number_regex ?? "",
          released: v.released,
        },
      });
      await api(`/api/imports/${b.id}/analyze`, { method: "POST" });
      reload();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Row gutter={24}>
      <Col xs={24} lg={13}>
        {b.source === "upload" && (
          <Card size="small" title="上傳資料夾" style={{ marginBottom: 16 }}>
            <input
              ref={fileRef}
              type="file"
              multiple
              hidden
              data-testid="import-folder-input"
              {...({ webkitdirectory: "", directory: "" } as object)}
              onChange={(e) => uploadFolder(e.target.files)}
            />
            <Space direction="vertical" style={{ width: "100%" }}>
              <Button icon={<UploadOutlined />} onClick={() => fileRef.current?.click()} loading={!!uploading} disabled={locked}>
                選擇電腦上的資料夾
              </Button>
              {uploading && <Progress percent={Math.round((uploading.done / uploading.total) * 100)} format={() => `${uploading.done}/${uploading.total}`} />}
              <Typography.Text type="secondary" data-testid="import-upload-count">
                已上傳 {b.counts.files} 個檔案（{fmtSize(b.counts.size)}）；可以分次選多個資料夾
              </Typography.Text>
            </Space>
          </Card>
        )}
        <Form form={form} layout="vertical" disabled={locked}>
          <Form.Item name="name" label="批次名稱" rules={[{ required: true, whitespace: true, message: "請填批次名稱" }]}>
            <Input maxLength={200} />
          </Form.Item>
          <Space size={24} align="start" wrap>
            <Form.Item name="project" label="歸到專案" extra="可直接輸入新的專案代號" style={{ width: 260 }}>
              <Select
                allowClear
                showSearch
                data-testid="import-project"
                placeholder="不指定"
                options={projects.map((p) => ({ value: p.code, label: `${p.code} ${p.name}` }))}
                onSearch={(t) => t && form.setFieldValue("project", t.trim().toUpperCase())}
                filterOption={(i, o) => String(o?.label ?? "").toLowerCase().includes(i.toLowerCase())}
              />
            </Form.Item>
            <Form.Item name="folder_as_project" label="第一層資料夾當專案" valuePropName="checked" tooltip="子資料夾名稱當專案代號（沒有的自動建立）；優先於上面的專案">
              <Switch />
            </Form.Item>
            <Form.Item name="released" label="匯入後直接標為已發行" valuePropName="checked" tooltip="舊圖已在使用：直接發行（稽核紀錄記為匯入發行）；不勾則是工作中，之後要送審">
              <Switch data-testid="import-released" />
            </Form.Item>
          </Space>
          <Form.Item
            name="number_regex"
            label="從檔名擷取圖號的規則"
            extra={
              <Space size={4} wrap>
                正規表示式，第一個括號是圖號；擷取不到的檔案改用自動編號。
                <a onClick={() => form.setFieldValue("number_regex", b.default_regex)}>預設：檔名開頭的編號</a>
                <a onClick={() => form.setFieldValue("number_regex", "")}>不擷取（全部自動編號）</a>
              </Space>
            }
          >
            <Input style={{ fontFamily: "monospace" }} data-testid="import-regex" />
          </Form.Item>
        </Form>
        <Space>
          <Button type="primary" onClick={analyze} loading={busy || locked} disabled={b.source === "upload" && !b.counts.files} data-testid="import-analyze">
            {locked ? "分析中…" : "分析並預覽"}
          </Button>
          {b.status === "analyzing" && b.total > 0 && (
            <Progress style={{ width: 240 }} percent={Math.round((b.progress / b.total) * 100)} format={() => `${b.progress}/${b.total}`} size="small" />
          )}
        </Space>
        {b.message && <Alert type="error" showIcon message={b.message} style={{ marginTop: 12 }} />}
      </Col>
      <Col xs={24} lg={11}>
        <Card size="small" title="圖號規則試算（範例檔名）" data-testid="import-regex-test">
          {tests.length ? (
            <Table
              size="small"
              rowKey="name"
              pagination={false}
              dataSource={tests}
              columns={[
                { title: "檔名", dataIndex: "name", ellipsis: true },
                {
                  title: "圖號",
                  render: (_, t) => (t.number ? <Typography.Text code>{t.number}</Typography.Text> : <Tag>自動編號</Tag>),
                },
                { title: "名稱", dataIndex: "title", ellipsis: true },
                { title: "版次", dataIndex: "revision", width: 50 },
              ]}
              footer={() =>
                tests.some((t) => t.problem) ? (
                  <Typography.Text type="warning" style={{ fontSize: 12 }}>
                    {tests.filter((t) => t.problem).map((t) => `${t.name}：${t.problem}`).join("；")}
                  </Typography.Text>
                ) : null
              }
            />
          ) : (
            <Typography.Text type="secondary">{b.source === "upload" ? "上傳檔案後顯示範例" : "分析後顯示範例"}</Typography.Text>
          )}
        </Card>
      </Col>
    </Row>
  );
}

// ---------------------------------------------------------------- 表格（預覽、失敗、抽查共用）

function useRows(bid: number, tab: string, q: string, version: number) {
  const [data, setData] = useState<RowsPage | null>(null);
  const [page, setPage] = useState(1);
  const load = useCallback(() => {
    api<RowsPage>(`/api/imports/${bid}/rows?tab=${tab}&q=${encodeURIComponent(q)}&page=${page}`).then(setData).catch(() => undefined);
  }, [bid, tab, q, page]);
  useEffect(load, [load, version]);
  useEffect(() => setPage(1), [tab, q]);
  return { data, page, setPage, load };
}

function FixModal({ row, bid, onDone, onClose }: { row: ImportRow | null; bid: number; onDone: () => void; onClose: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  useEffect(() => {
    if (row) form.setFieldsValue({ fix_number: row.fix_number || row.doc_number, fix_title: row.fix_title || row.title, fix_type: row.fix_type || row.doc_type });
  }, [row, form]);
  if (!row) return null;
  const save = async () => {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    try {
      await api(`/api/imports/${bid}/rows/${row.id}`, {
        method: "PATCH",
        json: { fix_number: v.fix_number ?? "", fix_title: v.fix_title === row.title ? "" : v.fix_title ?? "", fix_type: v.fix_type === row.doc_type ? "" : v.fix_type },
      });
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Modal title={`修正：${row.name}`} open onOk={save} onCancel={onClose} okText="套用" destroyOnHidden okButtonProps={{ "data-testid": "import-fix-ok" } as never}>
      <Typography.Paragraph type="secondary">來源：{row.rel_path}</Typography.Paragraph>
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item name="fix_number" label="圖號" extra="圖面與 3D 的末兩碼是版次；留空改用自動編號">
          <Input maxLength={64} data-testid="import-fix-number" />
        </Form.Item>
        <Form.Item name="fix_title" label="名稱">
          <Input maxLength={255} />
        </Form.Item>
        <Form.Item name="fix_type" label="類型">
          <Select options={Object.entries(TYPE_LABEL).map(([value, label]) => ({ value, label }))} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

function rowColumns(extra: "preview" | "result") {
  return [
    { title: "#", dataIndex: "seq", width: 50 },
    {
      title: "檔案",
      render: (_: unknown, r: ImportRow) => (
        <Tooltip title={r.rel_path}>
          <div style={{ maxWidth: 300, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.rel_path}</div>
        </Tooltip>
      ),
    },
    {
      title: extra === "preview" ? "動作" : "結果",
      width: 90,
      render: (_: unknown, r: ImportRow) =>
        extra === "preview" ? <Tag color={ACTION_TAG[r.action]?.color}>{ACTION_TAG[r.action]?.label}</Tag> : <Tag color={ROW_STATUS[r.status]?.color}>{ROW_STATUS[r.status]?.label}</Tag>,
    },
    {
      title: "圖號",
      width: 150,
      render: (_: unknown, r: ImportRow) =>
        r.document ? (
          <Link href={`/documents/${r.document.id}`}>{r.document.number}</Link>
        ) : r.doc_number ? (
          <Typography.Text code>{r.doc_number}</Typography.Text>
        ) : r.action === "new" ? (
          <Tag>自動編號</Tag>
        ) : null,
    },
    { title: "名稱", dataIndex: "title", ellipsis: true },
    { title: "類型", width: 72, render: (_: unknown, r: ImportRow) => TYPE_LABEL[r.doc_type] },
    { title: "版次", dataIndex: "revision", width: 50 },
  ];
}

// ---------------------------------------------------------------- 2. 預覽與修正

function PreviewStep({ b, reload }: { b: ImportBatch; reload: () => void }) {
  const { message, modal } = App.useApp();
  const [tab, setTab] = useState("new");
  const [q, setQ] = useState("");
  const [ver, setVer] = useState(0);
  const [fix, setFix] = useState<ImportRow | null>(null);
  const { data, page, setPage } = useRows(b.id, tab, q, ver);
  const c = data?.counts ?? b.counts;
  const editable = b.status === "ready";
  const refresh = () => {
    setVer((v) => v + 1);
    reload();
  };
  const patch = async (r: ImportRow, json: object) => {
    try {
      await api(`/api/imports/${b.id}/rows/${r.id}`, { method: "PATCH", json });
      refresh();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const start = () =>
    modal.confirm({
      title: `開始匯入 ${c.todo} 個檔案？`,
      content: `新文件 ${c.new}、新版次 ${c.revision}；跳過已匯入 ${c.skip}、排除 ${c.excluded}${c.item_create ? `；匯入後建立料號 ${c.item_create} 個圖號` : ""}。${b.released ? "匯入後直接標為已發行。" : ""}匯入在背景執行，可以關閉頁面。`,
      okText: "開始匯入",
      okButtonProps: { "data-testid": "import-start-ok" } as never,
      onOk: async () => {
        try {
          await api(`/api/imports/${b.id}/start`, { method: "POST" });
          reload();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  const items = async (on: boolean) => {
    await api(`/api/imports/${b.id}/create-items`, { method: "POST", json: { on } }).catch((e) => message.error(e.message));
    refresh();
  };
  const cols = [
    ...rowColumns("preview"),
    {
      title: "料號",
      width: 150,
      render: (_: unknown, r: ImportRow) =>
        r.item_match === "existing" ? (
          <Tag color="green">已有料號</Tag>
        ) : r.item_match === "part" ? (
          <Tag color="cyan">外購件</Tag>
        ) : r.item_match === "missing" ? (
          <Space size={4}>
            <Tag color="orange">沒有料號</Tag>
            {editable && (
              <Tooltip title="匯入後建立料號">
                <Switch size="small" checked={r.create_item} onChange={(v) => patch(r, { create_item: v })} data-testid={`import-item-${r.seq}`} />
              </Tooltip>
            )}
          </Space>
        ) : null,
    },
    {
      title: "說明",
      render: (_: unknown, r: ImportRow) =>
        r.problem ? <Typography.Text type={r.action === "skip" ? "secondary" : "warning"} style={{ fontSize: 12 }}>{r.problem}</Typography.Text> : null,
    },
    {
      title: "",
      width: 110,
      render: (_: unknown, r: ImportRow) =>
        editable && (
          <Space size={0}>
            {r.action !== "skip" && r.action !== "excluded" && (
              <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setFix(r)} aria-label="修正" data-testid={`import-fix-${r.seq}`} />
            )}
            {r.action !== "skip" && (
              <Button size="small" type="link" onClick={() => patch(r, { excluded: !r.excluded })} data-testid={`import-exclude-${r.seq}`}>
                {r.excluded ? "取消排除" : "排除"}
              </Button>
            )}
          </Space>
        ),
    },
  ];
  return (
    <>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        {[
          ["檔案", c.files],
          ["新文件", c.new],
          ["新版次", c.revision],
          ["需確認", c.problem],
          ["已匯入（跳過）", c.skip],
          ["沒有料號", c.item_missing],
        ].map(([t, v]) => (
          <Col key={t as string} xs={12} md={4}>
            <Statistic title={t} value={v as number} valueStyle={t === "需確認" && (v as number) > 0 ? { color: "#fa8c16" } : undefined} />
          </Col>
        ))}
      </Row>
      {c.problem > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={`${c.problem} 個檔案需要確認：擷取不到圖號、圖號重複或版次格式不對，會改用自動編號。可在「需確認」分頁逐筆修正圖號，或回上一步調整規則。`}
        />
      )}
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "new", label: `新文件（${c.new}）` },
          { key: "revision", label: `新版次（${c.revision}）` },
          { key: "problem", label: `需確認（${c.problem}）` },
          { key: "item", label: "料號對應" },
          { key: "skip", label: `已匯入（${c.skip}）` },
          { key: "excluded", label: `排除（${c.excluded}）` },
        ]}
        tabBarExtraContent={
          <Space>
            {tab === "item" && editable && c.item_missing > 0 && (
              <>
                <Button size="small" onClick={() => items(true)} data-testid="import-items-all">
                  全部建立料號
                </Button>
                <Button size="small" onClick={() => items(false)}>
                  全部不建立
                </Button>
              </>
            )}
            <Input.Search allowClear placeholder="路徑、圖號、名稱" onSearch={setQ} style={{ width: 220 }} />
          </Space>
        }
      />
      <Table<ImportRow>
        rowKey="id"
        size="small"
        dataSource={data?.items ?? []}
        loading={!data}
        columns={cols}
        data-testid="import-rows"
        onRow={(r) => ({ "data-testid": `import-row-${r.seq}` }) as never}
        pagination={{ current: page, pageSize: 100, total: data?.total ?? 0, onChange: setPage, showSizeChanger: false, hideOnSinglePage: true }}
      />
      <Space style={{ marginTop: 16 }}>
        <Button type="primary" size="large" onClick={start} disabled={!editable || !c.todo} data-testid="import-start">
          開始匯入（{c.todo} 個檔案）
        </Button>
        <Button icon={<DownloadOutlined />} href={authUrl(`/api/imports/${b.id}/report.xlsx`)}>
          匯出預覽 Excel
        </Button>
      </Space>
      <FixModal
        row={fix}
        bid={b.id}
        onClose={() => setFix(null)}
        onDone={() => {
          setFix(null);
          refresh();
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------- 3. 匯入與補做

function count(m: Record<string, number> | undefined, ...keys: string[]) {
  return keys.reduce((n, k) => n + (m?.[k] ?? 0), 0);
}

function RunStep({ b, reload }: { b: ImportBatch; reload: () => void }) {
  const { message } = App.useApp();
  const c = b.counts;
  const [ver, setVer] = useState(0);
  const [fix, setFix] = useState<ImportRow | null>(null);
  const { data } = useRows(b.id, "error", "", ver + c.error);
  const running = b.status === "running";
  const pp = b.postprocess ?? {};
  const act = async (path: string) => {
    try {
      await api(`/api/imports/${b.id}/${path}`, { method: "POST" });
      reload();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const pct = (done: number, total: number) => (total ? Math.round((done / total) * 100) : 100);
  const v = pp.versions ?? 0;
  const cadTotal = count(pp.cad, "pending", "running", "done", "failed");
  return (
    <>
      <Card size="small" title="匯入" style={{ marginBottom: 16 }}>
        <Progress
          percent={b.total ? Math.round((b.progress / b.total) * 100) : 100}
          status={running ? "active" : c.error ? "exception" : "success"}
          format={() => `${b.progress}/${b.total}`}
          data-testid="import-progress"
        />
        <Space size={24} style={{ marginTop: 8 }} wrap>
          <Statistic title="已匯入" value={c.done} valueStyle={{ color: "#52c41a" }} />
          <Statistic title="跳過" value={c.skip} />
          <Statistic title="失敗" value={c.error} valueStyle={c.error ? { color: "#ff4d4f" } : undefined} />
          <Statistic title="未處理" value={c.pending} />
        </Space>
        <div style={{ marginTop: 8 }}>
          {running ? (
            <Space>
              <Typography.Text type="secondary">背景匯入中，可以關閉頁面，稍後再回來看</Typography.Text>
              <Button onClick={() => act("cancel")} disabled={b.cancel_requested} danger>
                {b.cancel_requested ? "取消中…" : "取消"}
              </Button>
            </Space>
          ) : (
            <Space wrap>
              {b.message && <Alert type={c.error ? "warning" : "success"} showIcon message={b.message} data-testid="import-result" />}
              {(c.error > 0 || c.pending > 0) && (
                <Button icon={<ReloadOutlined />} onClick={() => act("retry")} data-testid="import-retry">
                  {c.pending > 0 ? "繼續匯入" : "重試失敗項目"}
                </Button>
              )}
            </Space>
          )}
        </div>
      </Card>
      {c.error > 0 && !running && (
        <Card size="small" title={`失敗的檔案（${c.error}）`} style={{ marginBottom: 16 }}>
          <Table<ImportRow>
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={data?.items ?? []}
            columns={[
              ...rowColumns("result"),
              { title: "原因", dataIndex: "error", render: (e: string) => <Typography.Text type="danger" style={{ fontSize: 12 }}>{e}</Typography.Text> },
              { title: "", width: 50, render: (_: unknown, r: ImportRow) => <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setFix(r)} aria-label="修正" /> },
            ]}
          />
        </Card>
      )}
      {(b.status === "done" || v > 0) && (
        <Card size="small" title="匯入後自動補做" extra={<Button size="small" icon={<ReloadOutlined />} onClick={reload}>更新</Button>} data-testid="import-postprocess">
          <Descriptions size="small" column={{ xs: 1, md: 2 }} bordered>
            <Descriptions.Item label="縮圖">
              <Progress size="small" percent={pct(count(pp.preview, "done", "none", "failed"), v)} format={() => `${count(pp.preview, "done")}/${v}${count(pp.preview, "failed") ? `，失敗 ${count(pp.preview, "failed")}` : ""}`} />
            </Descriptions.Item>
            <Descriptions.Item label="CAD Worker 轉檔與 BOM">
              {cadTotal ? (
                <Progress size="small" percent={pct(count(pp.cad, "done", "failed"), cadTotal)} format={() => `${count(pp.cad, "done")}/${cadTotal}${count(pp.cad, "failed") ? `，失敗 ${count(pp.cad, "failed")}` : ""}`} />
              ) : (
                <Typography.Text type="secondary">沒有 SolidWorks／DWG 檔案，或 CAD Worker 未啟用</Typography.Text>
              )}
            </Descriptions.Item>
            <Descriptions.Item label="內容索引與文字辨識">
              <Progress size="small" percent={pct(v - count(pp.content, "pending"), v)} format={() => `${v - count(pp.content, "pending")}/${v}`} />
            </Descriptions.Item>
            <Descriptions.Item label="2D 圖面檢查">
              {pp.titleblock?.total ? (
                <Progress size="small" percent={pct(pp.titleblock.done, pp.titleblock.total)} format={() => `${pp.titleblock?.done}/${pp.titleblock?.total}`} />
              ) : (
                <Typography.Text type="secondary">沒有有圖號的 2D 圖面</Typography.Text>
              )}
            </Descriptions.Item>
            <Descriptions.Item label="料號" span={2}>
              建立 {pp.items_created ?? 0} 個{pp.items_existing ? `；${pp.items_existing} 個已存在（發行時自動建立）` : ""}
              {pp.item_errors?.length ? <Typography.Text type="danger">；無法建立：{pp.item_errors.join("；")}</Typography.Text> : null}
            </Descriptions.Item>
          </Descriptions>
          {pp.queue_error && <Alert type="warning" message={`補做排程失敗：${pp.queue_error}`} style={{ marginTop: 8 }} />}
        </Card>
      )}
      <FixModal
        row={fix}
        bid={b.id}
        onClose={() => setFix(null)}
        onDone={() => {
          setFix(null);
          setVer((x) => x + 1);
          reload();
        }}
      />
    </>
  );
}

// ---------------------------------------------------------------- 4. 抽查

function CheckStep({ b, reload }: { b: ImportBatch; reload: () => void }) {
  const { message } = App.useApp();
  const [ver, setVer] = useState(0);
  const [size, setSize] = useState(b.sample_size);
  const [wrong, setWrong] = useState<ImportRow | null>(null);
  const [note, setNote] = useState("");
  const { data } = useRows(b.id, "sampled", "", ver);
  const c = data?.counts ?? b.counts;
  const canSample = b.status === "done" || b.status === "cancelled";
  const sample = async () => {
    try {
      await api(`/api/imports/${b.id}/sample`, { method: "POST", json: { size } });
      setVer((v) => v + 1);
      reload();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const mark = async (r: ImportRow, result: string, n = "") => {
    try {
      await api(`/api/imports/${b.id}/rows/${r.id}/check`, { method: "PATCH", json: { result, note: n } });
      setVer((v) => v + 1);
      reload();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  };
  const all = c.sampled > 0 && c.checked === c.sampled;
  return (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        <span>抽查份數</span>
        <InputNumber min={1} max={200} value={size} onChange={(v) => setSize(v ?? 20)} style={{ width: 80 }} />
        <Button type="primary" onClick={sample} disabled={!canSample || c.sampled >= size} data-testid="import-sample">
          {c.sampled ? "補抽到這個份數" : "隨機抽查"}
        </Button>
        <Typography.Text type="secondary">逐份打開核對圖號、版次、名稱與檔案內容；錯誤的到文件頁修正後再標成正確</Typography.Text>
      </Space>
      {c.sampled > 0 && (
        <Alert
          style={{ marginBottom: 12 }}
          showIcon
          data-testid="import-check-status"
          type={!all ? "info" : c.wrong ? "error" : "success"}
          message={
            !all ? (
              `已抽查 ${c.checked}/${c.sampled}`
            ) : (
              <>
                抽查完成：{c.sampled} 份{c.wrong ? `，${c.wrong} 份錯誤` : "全部正確"}。結果已寫入
                <Link href="/go-live">上線驗收</Link>的「試點機種的 NAS 舊圖匯入」與「舊圖抽查」。
              </>
            )
          }
        />
      )}
      <Table<ImportRow>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={data?.items ?? []}
        data-testid="import-checks"
        onRow={(r) => ({ "data-testid": `import-check-${r.seq}` }) as never}
        columns={[
          {
            title: "縮圖",
            width: 76,
            render: (_, r) =>
              r.document && r.version_id ? (
                <Image width={60} height={45} style={{ objectFit: "contain" }} src={`/api/documents/${r.document.id}/versions/${r.version_id}/thumbnail`} fallback="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="" />
              ) : null,
          },
          {
            title: "圖號（匯入的版次）",
            render: (_, r) => r.document && <Link href={`/documents/${r.document.id}`} target="_blank">{r.doc_number || r.document.number}</Link>,
          },
          { title: "名稱", render: (_, r) => r.document?.title },
          { title: "版次", width: 50, render: (_, r) => r.revision || r.document?.revision },
          { title: "來源路徑", dataIndex: "rel_path", ellipsis: true },
          {
            title: "結果",
            width: 230,
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <Space size={4}>
                  <Button size="small" type={r.check_result === "ok" ? "primary" : "default"} icon={<CheckOutlined />} onClick={() => mark(r, "ok")} data-testid={`import-ok-${r.seq}`}>
                    正確
                  </Button>
                  <Button
                    size="small"
                    danger={r.check_result === "wrong"}
                    type={r.check_result === "wrong" ? "primary" : "default"}
                    icon={<CloseOutlined />}
                    onClick={() => {
                      setNote(r.check_note);
                      setWrong(r);
                    }}
                    data-testid={`import-wrong-${r.seq}`}
                  >
                    錯誤
                  </Button>
                </Space>
                {r.check_note && <Typography.Text type="danger" style={{ fontSize: 12 }}>{r.check_note}</Typography.Text>}
                {r.checked_by && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.checked_by} {r.checked_at?.slice(0, 10)}</Typography.Text>}
              </Space>
            ),
          },
        ]}
      />
      <Modal
        title={`標成錯誤：${wrong?.document?.number ?? ""}`}
        open={!!wrong}
        onCancel={() => setWrong(null)}
        okText="記錄"
        okButtonProps={{ "data-testid": "import-wrong-ok" } as never}
        onOk={async () => {
          if (!note.trim()) return message.warning("請寫明哪裡不對");
          if (wrong && (await mark(wrong, "wrong", note))) setWrong(null);
        }}
      >
        <Input.TextArea rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="例：名稱應為「主殼體」；版次應為 04" data-testid="import-wrong-note" />
      </Modal>
    </>
  );
}

// ---------------------------------------------------------------- 頁面

export default function ImportBatchPage() {
  const { message } = App.useApp();
  const router = useRouter();
  const { id } = useParams<{ id: string }>();
  const [b, setB] = useState<ImportBatch | null>(null);
  const [step, setStep] = useState<number | null>(null);
  const load = useCallback(() => {
    api<ImportBatch>(`/api/imports/${id}`)
      .then((x) => {
        setB(x);
        setStep((cur) => {
          const auto = stepOf(x.status);
          if (cur === null) return x.counts.sampled ? 3 : auto;
          return auto > cur || (cur === 1 && auto === 0) ? auto : cur;
        });
      })
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);
  // 分析與匯入在背景執行：輪詢進度
  useEffect(() => {
    if (!b || (b.status !== "analyzing" && b.status !== "running")) return;
    const t = setTimeout(load, 1500);
    return () => clearTimeout(t);
  }, [b, load]);
  const auto = useMemo(() => (b ? stepOf(b.status) : 0), [b]);
  if (!b || step === null) return <Card loading />;
  const done = b.status === "done" || b.status === "cancelled";
  const remove = async () => {
    try {
      await api(`/api/imports/${b.id}`, { method: "DELETE" });
      router.push("/imports");
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Card
      title={
        <Space>
          <Link href="/imports">舊圖匯入</Link>/<span data-testid="import-title">{b.name}</span>
          <Tag color={IMPORT_STATUS[b.status]?.color} data-testid="import-status">
            {IMPORT_STATUS[b.status]?.label}
          </Tag>
        </Space>
      }
      extra={
        <Space>
          <Typography.Text type="secondary">{b.source === "mount" ? `NAS：/${b.source_path}` : "從電腦上傳"}</Typography.Text>
          <Button icon={<DownloadOutlined />} href={authUrl(`/api/imports/${b.id}/report.xlsx`)} disabled={!b.counts.files} data-testid="import-report">
            匯出 Excel
          </Button>
          <Popconfirm title="刪除這個批次？" description="只刪除匯入紀錄與暫存檔，已匯入的文件不受影響" onConfirm={remove} disabled={b.status === "running" || b.status === "analyzing"}>
            <Button icon={<DeleteOutlined />} disabled={b.status === "running" || b.status === "analyzing"} aria-label="刪除批次" />
          </Popconfirm>
        </Space>
      }
    >
      <Steps
        current={step}
        onChange={(s) => setStep(s)}
        style={{ marginBottom: 24 }}
        items={[
          { title: "來源與設定", description: b.source === "upload" ? "上傳資料夾、圖號規則" : "圖號規則", disabled: auto >= 2 },
          { title: "預覽與修正", description: `${b.counts.todo} 個檔案要匯入`, disabled: auto < 1 },
          { title: "匯入", description: done ? `已匯入 ${b.counts.done}` : b.status === "running" ? "匯入中" : "", disabled: auto < 2 },
          { title: "抽查", description: b.counts.sampled ? `${b.counts.checked}/${b.counts.sampled}` : "", disabled: !done },
        ]}
        data-testid="import-steps"
      />
      {step === 0 && <SettingsStep b={b} reload={load} />}
      {step === 1 && <PreviewStep b={b} reload={load} />}
      {step === 2 && <RunStep b={b} reload={load} />}
      {step === 3 && <CheckStep b={b} reload={load} />}
    </Card>
  );
}
