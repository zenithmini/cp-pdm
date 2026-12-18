"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Empty, Form, Input, Modal, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, CALC_PACK_AXES, type CalcPack, type CalcPackRow, type CalcPackStatus, type Project } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

/** 計算包狀態標籤：不合格、需重新計算、警告、規格表未發行變更。 */
export function PackStatusTags({ s }: { s: CalcPackStatus }) {
  return (
    <Space size={4} wrap data-testid="pack-status">
      {s.runs === 0 ? <Tag>沒有紀錄</Tag> : s.ng === 0 ? <Tag color="green">全部合格</Tag> : <Tag color="red">{s.ng} 筆不合格</Tag>}
      {s.stale > 0 && <Tag color="orange">{s.stale} 筆需重新計算</Tag>}
      {s.unmet > 0 && <Tag color="red">{s.unmet} 項不符合需求</Tag>}
      {s.warnings > 0 && <Tag color="gold">{s.warnings} 項注意</Tag>}
      {s.released ? (
        <Tag color={s.changed ? "orange" : "blue"}>{s.changed ? `第 ${s.rev} 版後有變更` : `已發行第 ${s.rev} 版`}</Tag>
      ) : (
        <Tag>規格表未發行</Tag>
      )}
    </Space>
  );
}

function NewPackModal({ open, onClose, modelId }: { open: boolean; onClose: () => void; modelId?: number }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [form] = Form.useForm();
  const [projects, setProjects] = useState<Project[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (open) api<Project[]>("/api/projects").then(setProjects).catch(() => {});
  }, [open]);
  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const p = await api<CalcPack>("/api/calc-packs", {
        method: "POST",
        json: {
          model_document_id: v.model?.[0],
          project_id: v.project_id ?? null,
          title: v.title ?? "",
          variant: v.variant ?? "",
          axes: (v.axes ?? []).map((t: string) => ({ axis_type: t })),
        },
      });
      message.success(`已建立計算包 ${p.number}`);
      router.push(`/mech-calc/packs/${p.id}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title="新建機種計算包"
      open={open}
      onOk={save}
      onCancel={onClose}
      okText="建立"
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "pack-new-ok" } as never}
    >
      <Form form={form} layout="vertical" preserve={false} initialValues={{ model: modelId ? [modelId] : [], axes: ["c"] }}>
        <Form.Item name="model" label="機種（頂層組立）" rules={[{ required: true, type: "array", min: 1, message: "請選機種" }]} hidden={!!modelId}>
          <DocPicker maxCount={1} />
        </Form.Item>
        <Space.Compact block>
          <Form.Item name="variant" label="版本" style={{ width: "40%" }} extra="例如標準版、重載版">
            <Input maxLength={100} data-testid="pack-new-variant" />
          </Form.Item>
          <Form.Item name="title" label="名稱" style={{ width: "60%" }} extra="空白時用機種名稱">
            <Input maxLength={200} />
          </Form.Item>
        </Space.Compact>
        <Form.Item name="project_id" label="專案（選填）" extra="關聯專案後，規格項目可對照該專案的設計需求">
          <Select allowClear showSearch optionFilterProp="label" options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} data-testid="pack-new-project" />
        </Form.Item>
        <Form.Item name="axes" label="軸">
          <Select mode="multiple" options={CALC_PACK_AXES} data-testid="pack-new-axes" />
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** 計算包清單：機構計算頁的分頁，或組立文件頁（modelId）。 */
export default function CalcPackList({ modelId }: { modelId?: number }) {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [rows, setRows] = useState<CalcPackRow[] | null>(null);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const load = useCallback(() => {
    const sp = new URLSearchParams();
    if (modelId) sp.set("model_document_id", String(modelId));
    if (q.trim()) sp.set("q", q.trim());
    api<{ items: CalcPackRow[] }>(`/api/calc-packs?${sp}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [modelId, q, message]);
  useEffect(load, [load]);
  return (
    <>
      <Typography.Paragraph type="secondary">
        把同一機種的計算紀錄依軸分組成「計算包」，自動產生客戶用規格表；任一紀錄改了或需重新計算，整包會標示出來。規格表可發行凍結版次、匯出 Excel／PDF，並整包寫成一份計算書。
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        {!modelId && <Input.Search allowClear placeholder="編號、名稱或版本" style={{ width: 220 }} onSearch={setQ} />}
        {canEdit(user) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} data-testid="pack-new">
            新建計算包
          </Button>
        )}
      </Space>
      <Table<CalcPackRow>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        data-testid="pack-list"
        locale={{ emptyText: <Empty description="還沒有計算包" /> }}
        columns={[
          { title: "編號", dataIndex: "number", width: 130, render: (v, r) => <Link href={`/mech-calc/packs/${r.id}`}>{v}</Link> },
          { title: "名稱", dataIndex: "title", render: (v, r) => `${v}${r.variant ? `（${r.variant}）` : ""}` },
          ...(modelId
            ? []
            : [
                {
                  title: "機種",
                  width: 200,
                  render: (_: unknown, r: CalcPackRow) => <Link href={`/documents/${r.model_document.id}`}>{r.model_document.full_number}</Link>,
                },
              ]),
          { title: "專案", width: 140, render: (_, r) => (r.project ? r.project.code : "—") },
          { title: "紀錄", width: 60, render: (_, r) => r.status.runs },
          { title: "狀態", width: 300, render: (_, r) => <PackStatusTags s={r.status} /> },
          { title: "更新", dataIndex: "updated_at", width: 100, render: (v: string | null) => (v ? v.slice(0, 10) : "") },
        ]}
      />
      <NewPackModal open={open} onClose={() => setOpen(false)} modelId={modelId} />
    </>
  );
}
