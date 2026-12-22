"use client";

import { CopyOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, ExperimentOutlined, FileAddOutlined, ReloadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Form, Input, Modal, Popconfirm, Radio, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import CalcRunParts from "@/components/CalcRunParts";
import DocPicker from "@/components/DocPicker";
import { CamExportButtons } from "@/components/CamCurveChart";
import MechCalcResult, { fmtNum, OkTag } from "@/components/MechCalcResult";
import { api, authUrl, CAM_TOOLS, type MechRun, type MechTools } from "@/lib/api";
import { CAM_RUN_TOOLS } from "@/components/CamCaseModal";
import { canEdit, useCurrentUser } from "@/lib/session";

type Diff = Record<string, { before: number | null; after: number }>;

function ToCalcModal({ run, open, onClose, onDone }: { run: MechRun; open: boolean; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [mode, setMode] = useState<"new" | "existing">(run.calc_document ? "existing" : "new");
  const [saving, setSaving] = useState(false);
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const json =
        mode === "existing" ? { calc_document_id: v.calc?.[0] } : { doc_number: v.doc_number?.trim() || null, title: v.title ?? "" };
      const r = await api<{ calc_document: { full_number: string } }>(`/api/mech-calc/runs/${run.id}/to-calc`, { method: "POST", json });
      message.success(`已寫入計算書 ${r.calc_document.full_number}`);
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title="寫入計算書"
      open={open}
      onOk={save}
      onCancel={onClose}
      okText="寫入"
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "mech-tocalc-ok" } as never}
    >
      <Typography.Paragraph type="secondary">
        判定項目寫入計算書的關鍵結果，名稱前面加上 {run.number}；再寫一次會取代同編號的項目。
        {run.document ? `計算書會關聯到 ${run.document.full_number}。` : "這筆紀錄沒有計算對象，不會建立關聯。"}
      </Typography.Paragraph>
      <Radio.Group
        value={mode}
        onChange={(e) => setMode(e.target.value)}
        style={{ marginBottom: 12 }}
        options={[
          { value: "new", label: "建立新的計算書" },
          { value: "existing", label: "寫入既有計算書" },
        ]}
        data-testid="mech-tocalc-mode"
      />
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        key={`${open}-${mode}`}
        initialValues={{ title: `${run.title}計算書`, calc: run.calc_document ? [run.calc_document.id] : [] }}
      >
        {mode === "new" ? (
          <>
            <Form.Item name="title" label="計算書名稱" rules={[{ required: true, whitespace: true, message: "請填名稱" }]}>
              <Input maxLength={255} data-testid="mech-tocalc-title" />
            </Form.Item>
            <Form.Item name="doc_number" label="圖號" extra="空白時依編碼規則自動給號；檔案為這筆計算的 Excel">
              <Input maxLength={40} data-testid="mech-tocalc-number" />
            </Form.Item>
          </>
        ) : (
          <Form.Item name="calc" label="計算書文件" rules={[{ required: true, type: "array", min: 1, message: "請選計算書" }]} extra="要是「計算書」類型、在編輯中的文件">
            <DocPicker maxCount={1} initial={run.calc_document ? [{ id: run.calc_document.id, doc_number: run.calc_document.full_number, title: run.calc_document.title } as never] : []} />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

export default function RunPage() {
  const { message } = App.useApp();
  const router = useRouter();
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const editable = canEdit(user);
  const [run, setRun] = useState<MechRun | null>(null);
  const [meta, setMeta] = useState<MechTools | null>(null);
  const [diff, setDiff] = useState<Diff | null>(null);
  const [toCalc, setToCalc] = useState(false);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    api<MechRun>(`/api/mech-calc/runs/${id}`)
      .then(setRun)
      .catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<MechTools>("/api/mech-calc/tools").then(setMeta);
  }, []);

  if (!run) return <Card loading />;
  const tool = meta?.tools.find((t) => t.key === run.tool);
  const label = (k: string, v: unknown) => {
    const f = tool?.fields.find((x) => x.key === k);
    const opt = f?.options.find((o) => String(o.value) === String(v));
    return opt ? opt.label : String(v);
  };

  const recheck = async () => {
    setBusy(true);
    try {
      const r = await api<{ run: MechRun; diff: Diff }>(`/api/mech-calc/runs/${run.id}/recheck`, { method: "POST" });
      setRun(r.run);
      setDiff(r.diff);
      message.success("已用目前參數重新計算");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const copy = async () => {
    try {
      const r = await api<MechRun>(`/api/mech-calc/runs/${run.id}/copy`, { method: "POST" });
      message.success(`已複製為 ${r.number}`);
      router.push(`/mech-calc/runs/${r.id}`);
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const remove = async () => {
    try {
      await api(`/api/mech-calc/runs/${run.id}`, { method: "DELETE" });
      message.success("已刪除");
      router.push("/mech-calc?tab=runs");
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  return (
    <Space direction="vertical" style={{ width: "100%" }} size={12}>
      <Card
        title={
          <Space>
            <span data-testid="mech-run-number">{run.number}</span>
            <span>{run.title}</span>
            <OkTag ok={run.ok} testid="mech-run-ok" />
          </Space>
        }
        extra={
          <Space wrap>
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/mech-calc/runs/${run.id}/export.xlsx`)}>
              匯出 Excel
            </Button>
            {editable && (
              <>
                <Link href={`/mech-calc?run=${run.id}`}>
                  <Button icon={<EditOutlined />} data-testid="mech-run-edit">
                    修改
                  </Button>
                </Link>
                <Button icon={<CopyOutlined />} onClick={copy}>
                  複製
                </Button>
                {CAM_RUN_TOOLS.includes(run.tool) && (
                  <Link href={`/cam-cases?new=1&runs=${run.id}`}>
                    <Button icon={<ExperimentOutlined />} data-testid="mech-run-tocam">
                      建立凸輪案例
                    </Button>
                  </Link>
                )}
                <Button type="primary" icon={<FileAddOutlined />} onClick={() => setToCalc(true)} data-testid="mech-run-tocalc">
                  寫入計算書
                </Button>
                <Popconfirm title="刪除這筆計算紀錄？" onConfirm={remove}>
                  <Button danger icon={<DeleteOutlined />} />
                </Popconfirm>
              </>
            )}
          </Space>
        }
      >
        {run.stale && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="mech-run-stale"
            message="需重新計算：帶入的料號參數或材料數值已經改了"
            description={run.stale_fields.map((s) => `${s.label}：${s.old ?? "—"} → ${s.new ?? "—"}`).join("；")}
            action={
              editable && (
                <Button size="small" icon={<ReloadOutlined />} loading={busy} onClick={recheck} data-testid="mech-run-recheck">
                  重新計算
                </Button>
              )
            }
          />
        )}
        {diff && (
          <Table
            size="small"
            pagination={false}
            style={{ marginBottom: 12 }}
            rowKey="name"
            data-testid="mech-run-diff"
            title={() => "重新計算前後"}
            dataSource={Object.entries(diff).map(([name, d]) => ({ name, ...d }))}
            columns={[
              { title: "判定項目", dataIndex: "name" },
              { title: "重新計算前", dataIndex: "before", align: "right", render: (v) => fmtNum(v) },
              { title: "重新計算後", dataIndex: "after", align: "right", render: (v) => fmtNum(v) },
            ]}
          />
        )}
        <Descriptions size="small" column={{ xs: 1, md: 3 }} bordered>
          <Descriptions.Item label="工具">{run.tool_label}</Descriptions.Item>
          <Descriptions.Item label="計算對象">
            {run.document ? <Link href={`/documents/${run.document.id}?tab=calc`}>{run.document.full_number} {run.document.title}</Link> : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="外購件">{run.part ? `${run.part.part_number} ${run.part.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="計算書">
            {run.calc_document ? (
              <Link href={`/documents/${run.calc_document.id}`} data-testid="mech-run-calcdoc">
                {run.calc_document.full_number} {run.calc_document.title}
              </Link>
            ) : (
              "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="建立人">{run.created_by}</Descriptions.Item>
          <Descriptions.Item label="更新">{run.updated_at?.slice(0, 16).replace("T", " ")}</Descriptions.Item>
          {run.packs?.length ? (
            <Descriptions.Item label="所屬計算包" span={3}>
              <Space size={12} wrap data-testid="mech-run-packs">
                {run.packs.map((p) => (
                  <Link key={`${p.id}-${p.axis}`} href={`/mech-calc/packs/${p.id}`}>
                    {p.number} {p.title}
                    {p.variant && `（${p.variant}）`}｜{p.axis}
                  </Link>
                ))}
              </Space>
            </Descriptions.Item>
          ) : null}
          {run.note ? (
            <Descriptions.Item label="備註" span={3}>
              {run.note}
            </Descriptions.Item>
          ) : null}
        </Descriptions>
      </Card>
      <Card size="small" title="輸入">
        <Descriptions size="small" column={{ xs: 1, sm: 2, lg: 4 }} data-testid="mech-run-inputs">
          {(tool?.fields ?? [])
            .filter((f) => run.inputs[f.key] !== null && run.inputs[f.key] !== undefined && run.inputs[f.key] !== "")
            .map((f) => (
              <Descriptions.Item key={f.key} label={f.label} span={f.type === "textarea" ? "filled" : undefined}>
                {f.type === "textarea" ? (
                  <pre style={{ margin: 0, fontSize: 12, maxHeight: 220, overflow: "auto", whiteSpace: "pre" }} data-testid={`mech-run-text-${f.key}`}>
                    {String(run.inputs[f.key])}
                  </pre>
                ) : (
                  label(f.key, run.inputs[f.key])
                )}{" "}
                {f.type === "number" ? f.unit : ""}
                {run.source_links?.[f.key] ? (
                  <Typography.Text type="secondary" style={{ marginLeft: 4, fontSize: 12 }}>
                    （來自 <Link href={`/mech-calc/runs/${run.source_links[f.key].run_id}`}>{run.source_links[f.key].number ?? `#${run.source_links[f.key].run_id}`}</Link>）
                  </Typography.Text>
                ) : (
                  run.source_fields.includes(f.key) && (
                    <Typography.Text type="secondary" style={{ marginLeft: 4, fontSize: 12 }}>
                      （帶入）
                    </Typography.Text>
                  )
                )}
              </Descriptions.Item>
            ))}
        </Descriptions>
      </Card>
      <Card size="small" title="結果" extra={CAM_TOOLS.includes(run.tool) ? <CamExportButtons tool={run.tool} runId={run.id} /> : null}>
        <MechCalcResult result={{ tool: run.tool, inputs: run.inputs, outputs: run.outputs, checks: run.checks, ok: run.ok, notes: run.notes, extra: run.extra }} />
      </Card>
      <CalcRunParts runId={run.id} editable={editable} onChanged={load} />
      {toCalc && (
        <ToCalcModal
          run={run}
          open={toCalc}
          onClose={() => setToCalc(false)}
          onDone={() => {
            setToCalc(false);
            load();
          }}
        />
      )}
    </Space>
  );
}
