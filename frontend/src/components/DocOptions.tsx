"use client";

import { DeleteOutlined, DownloadOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Radio,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import OptionPicker from "@/components/OptionPicker";
import {
  api,
  OPTION_MODE,
  OPTION_RULE,
  type ModelOptions,
  type OptionCandidate,
  type OptionGroup,
  type OptionPreview,
  type OptionPreviewLine,
  type OptionRuleKind,
  type OptionValue,
} from "@/lib/api";

type PickedItem = { key: string; kind: "document" | "part"; id: number; label: string; quantity_override: number | null };
const ckey = (kind: string, id: number) => `${kind}-${id}`;

/** 文件頁「選配」分頁（P48）：機種的選配群組、選項、對應子件、規則與配置試算。 */
export default function DocOptions({ docId, editable }: { docId: number; editable: boolean }) {
  const { message } = App.useApp();
  const [data, setData] = useState<ModelOptions | null>(null);
  const [cands, setCands] = useState<OptionCandidate[] | null>(null);
  const [groupEdit, setGroupEdit] = useState<Partial<OptionGroup> | null>(null);
  const [valueEdit, setValueEdit] = useState<{ group: OptionGroup; value: Partial<OptionValue> } | null>(null);
  const [picked, setPicked] = useState<PickedItem[]>([]);
  const [ruleFor, setRuleFor] = useState<OptionValue | null>(null);
  const [busy, setBusy] = useState(false);
  const [trial, setTrial] = useState<number[] | undefined>(undefined);
  const [preview, setPreview] = useState<OptionPreview | null>(null);
  const [trialKey, setTrialKey] = useState("");
  const [gForm] = Form.useForm();
  const [vForm] = Form.useForm();
  const [rForm] = Form.useForm();

  const load = useCallback(async () => {
    try {
      setData(await api<ModelOptions>(`/api/documents/${docId}/options`));
    } catch (e) {
      message.error((e as Error).message);
    }
  }, [docId, message]);

  useEffect(() => {
    load();
  }, [load]);

  async function call(path: string, method: string, json?: unknown, ok = "已儲存") {
    setBusy(true);
    try {
      setData(await api<ModelOptions>(path, { method, json }));
      message.success(ok);
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function ensureCands() {
    if (cands) return cands;
    try {
      const c = await api<OptionCandidate[]>(`/api/documents/${docId}/options/candidates`);
      setCands(c);
      return c;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    }
  }

  async function saveGroup() {
    const v = await gForm.validateFields();
    const done = groupEdit?.id
      ? await call(`/api/option-groups/${groupEdit.id}`, "PUT", v)
      : await call(`/api/documents/${docId}/option-groups`, "POST", v, "已新增群組");
    if (done) setGroupEdit(null);
  }

  async function openValue(group: OptionGroup, value: Partial<OptionValue>) {
    await ensureCands();
    setPicked(
      (value.items ?? []).map((it) => ({
        key: ckey(it.kind, it.target_id),
        kind: it.kind,
        id: it.target_id,
        label: `${it.number} ${it.name}`,
        quantity_override: it.quantity_override,
      })),
    );
    setValueEdit({ group, value });
  }

  async function saveValue() {
    if (!valueEdit) return;
    const v = await vForm.validateFields();
    const body = {
      ...v,
      items: picked.map((p) => ({ [p.kind === "part" ? "part_id" : "document_id"]: p.id, quantity_override: p.quantity_override })),
    };
    const done = valueEdit.value.id
      ? await call(`/api/option-values/${valueEdit.value.id}`, "PUT", body)
      : await call(`/api/option-groups/${valueEdit.group.id}/values`, "POST", body, "已新增選項");
    if (done) {
      setValueEdit(null);
      setCands(null);
    }
  }

  async function saveRule() {
    if (!ruleFor) return;
    const v = await rForm.validateFields();
    if (await call(`/api/option-values/${ruleFor.id}/rules`, "POST", v, "已新增規則")) setRuleFor(null);
  }

  async function runTrial(ids: number[] | undefined) {
    try {
      setPreview(await api<OptionPreview>(`/api/documents/${docId}/options/validate`, { method: "POST", json: { values: ids ?? null } }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!data) return <Card loading />;
  // 選配定義改了：試算回到預設值重算
  const structKey = JSON.stringify(data.groups.map((g) => [g.id, g.mode, g.required, g.values.map((v) => [v.id, v.is_default, v.rules.length])]));
  if (structKey !== trialKey) {
    setTrialKey(structKey);
    setTrial(undefined);
    setPreview(null);
  }
  const allValues = data.groups.flatMap((g) => g.values.map((v) => ({ v, g })));
  const exportUrl = `/api/documents/${docId}/options/bom.xlsx?${(trial ?? data.defaults).map((i) => `values=${i}`).join("&")}`;

  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="doc-options">
      <Space style={{ justifyContent: "space-between", width: "100%" }}>
        <Typography.Text type="secondary">
          機種 BOM 放所有可選的子組立（150% BOM）。被選項對應到的子件只有選到的機台才會裝，其他是標準件。登記機台時勾選配置，凍結組態只放入選到的子件。
        </Typography.Text>
        {editable && (
          <Button
            icon={<PlusOutlined />}
            onClick={() => setGroupEdit({ mode: "single", required: false })}
            data-testid="opt-group-add"
          >
            新增選配群組
          </Button>
        )}
      </Space>
      {data.checks.map((c, i) => (
        <Alert key={i} type={c.level === "info" ? "info" : c.level} showIcon message={c.message} style={{ padding: "4px 12px" }} />
      ))}
      {data.machines_without_options > 0 && (
        <Alert
          type="info"
          showIcon
          message={`有 ${data.machines_without_options} 台機台是在定義選配之前登記的，沒有記錄配置；下次凍結會套用預設值`}
        />
      )}
      {!data.groups.length && <Empty description="這個機種還沒有選配，所有機台都用相同的 BOM" />}

      {data.groups.map((g) => (
        <Card
          key={g.id}
          size="small"
          data-testid={`opt-card-${g.code}`}
          title={
            <Space>
              <span>
                {g.name}（{g.code}）
              </span>
              <Tag>{g.mode_label}</Tag>
              {g.required && <Tag color="red">必選</Tag>}
              {g.note && <Typography.Text type="secondary">{g.note}</Typography.Text>}
            </Space>
          }
          extra={
            editable && (
              <Space>
                <Button size="small" icon={<PlusOutlined />} onClick={() => openValue(g, {})} data-testid={`opt-value-add-${g.code}`}>
                  新增選項
                </Button>
                <Button
                  size="small"
                  icon={<EditOutlined />}
                  onClick={() => setGroupEdit(g)}
                />
                <Popconfirm title={`刪除群組 ${g.name} 與所有選項？`} onConfirm={() => call(`/api/option-groups/${g.id}`, "DELETE", undefined, "已刪除")}>
                  <Button size="small" danger icon={<DeleteOutlined />} />
                </Popconfirm>
              </Space>
            )
          }
        >
          <Table<OptionValue>
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={g.values}
            locale={{ emptyText: "還沒有選項" }}
            columns={[
              { title: "代碼", dataIndex: "code", width: 90 },
              {
                title: "選項",
                width: 170,
                render: (_, v) => (
                  <Space size={4}>
                    {v.name}
                    {v.is_default && <Tag color="blue">預設</Tag>}
                  </Space>
                ),
              },
              {
                title: "對應子件",
                render: (_, v) => (
                  <Space size={4} wrap>
                    {v.items.map((it) => (
                      <Tag key={it.id}>
                        <Link href={it.link}>{it.number}</Link> {it.name}
                        {it.quantity_override != null && ` ×${it.quantity_override}`}
                      </Tag>
                    ))}
                    {!v.items.length && <Typography.Text type="secondary">—</Typography.Text>}
                  </Space>
                ),
              },
              {
                title: "規則",
                width: 280,
                render: (_, v) => (
                  <Space size={4} wrap>
                    {v.rules.map((r) => (
                      <Tag
                        key={r.id}
                        color={r.kind === "requires" ? "gold" : "volcano"}
                        closable={editable}
                        onClose={(e) => {
                          e.preventDefault();
                          call(`/api/option-rules/${r.id}`, "DELETE", undefined, "已刪除規則");
                        }}
                      >
                        {r.kind_label} {r.target}
                      </Tag>
                    ))}
                    {editable && (
                      <Button
                        size="small"
                        type="link"
                        onClick={() => setRuleFor(v)}
                        data-testid={`opt-rule-add-${v.code}`}
                      >
                        加規則
                      </Button>
                    )}
                  </Space>
                ),
              },
              {
                title: "選用台數",
                width: 110,
                render: (_, v) =>
                  v.usage.total ? (
                    <Link href={`/machines?model=${docId}&option=${v.id}`}>
                      {v.usage.total} 台{v.usage.building ? `（組裝中 ${v.usage.building}）` : ""}
                    </Link>
                  ) : (
                    "—"
                  ),
              },
              ...(editable
                ? [
                    {
                      title: "",
                      width: 80,
                      render: (_: unknown, v: OptionValue) => (
                        <Space size={0}>
                          <Button type="text" size="small" icon={<EditOutlined />} onClick={() => openValue(g, v)} />
                          <Popconfirm
                            title={`刪除選項 ${v.name}？`}
                            onConfirm={() => call(`/api/option-values/${v.id}`, "DELETE", undefined, "已刪除")}
                          >
                            <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                          </Popconfirm>
                        </Space>
                      ),
                    },
                  ]
                : []),
            ]}
          />
        </Card>
      ))}

      {data.groups.length > 0 && (
        <Card
          size="small"
          title="配置試算"
          data-testid="opt-trial"
          extra={
            <Button size="small" icon={<DownloadOutlined />} href={exportUrl}>
              匯出配置 BOM
            </Button>
          }
        >
          <Space direction="vertical" style={{ width: "100%" }}>
            <OptionPicker
              key={structKey}
              modelId={docId}
              value={trial}
              onChange={(v) => {
                setTrial(v);
                runTrial(v);
              }}
            />
            {preview && (
              <>
                <Typography.Text data-testid="opt-trial-counts">
                  {preview.number}：{preview.counts.total} 項中裝 {preview.counts.kept} 項、不裝 {preview.counts.removed} 項
                  {preview.counts.changed ? `、數量改變 ${preview.counts.changed} 項` : ""}（{preview.text || "沒有選配"}）
                </Typography.Text>
                <Table<OptionPreviewLine>
                  rowKey="path"
                  size="small"
                  pagination={false}
                  dataSource={preview.lines}
                  scroll={{ y: 360 }}
                  rowClassName={(r) => (r.status === "removed" ? "opt-removed" : "")}
                  columns={[
                    {
                      title: "圖號／料號",
                      render: (_, r) => (
                        <span
                          style={{
                            paddingLeft: (r.level - 1) * 18,
                            textDecoration: r.status === "removed" ? "line-through" : undefined,
                            color: r.status === "removed" ? "#999" : undefined,
                          }}
                        >
                          {r.number}
                        </span>
                      ),
                    },
                    { title: "名稱", dataIndex: "name" },
                    { title: "項次", dataIndex: "path", width: 80 },
                    {
                      title: "數量",
                      width: 110,
                      align: "right",
                      render: (_, r) =>
                        r.status === "removed" ? "—" : r.status === "changed" ? `${r.quantity} → ${r.configured_quantity}` : r.quantity,
                    },
                    {
                      title: "",
                      width: 110,
                      render: (_, r) =>
                        r.status === "removed" ? (
                          <Tag>不裝</Tag>
                        ) : r.status === "changed" ? (
                          <Tag color="orange">數量改變</Tag>
                        ) : r.option ? (
                          <Tag color="geekblue">選配</Tag>
                        ) : null,
                    },
                  ]}
                />
              </>
            )}
          </Space>
        </Card>
      )}

      <Modal
        title={groupEdit?.id ? `修改群組 ${groupEdit.name}` : "新增選配群組"}
        open={!!groupEdit}
        onCancel={() => setGroupEdit(null)}
        onOk={saveGroup}
        destroyOnClose
        okButtonProps={{ loading: busy, "data-testid": "opt-group-ok" } as never}
      >
        <Form form={gForm} layout="vertical" preserve={false} initialValues={groupEdit ?? undefined}>
          <Space>
            <Form.Item name="code" label="代碼" rules={[{ required: true, pattern: /^[A-Za-z0-9][A-Za-z0-9_-]*$/, message: "英文字母、數字、- 或 _" }]}>
              <Input maxLength={32} style={{ width: 140 }} placeholder="MOTOR" data-testid="opt-group-code" />
            </Form.Item>
            <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
              <Input maxLength={100} style={{ width: 240 }} placeholder="驅動馬達" data-testid="opt-group-name" />
            </Form.Item>
          </Space>
          <Space size="large">
            <Form.Item name="mode" label="選擇方式">
              <Radio.Group options={Object.entries(OPTION_MODE).map(([value, label]) => ({ value, label }))} />
            </Form.Item>
            <Form.Item name="required" valuePropName="checked" label=" ">
              <Checkbox data-testid="opt-group-required">必選</Checkbox>
            </Form.Item>
          </Space>
          <Form.Item name="note" label="說明">
            <Input maxLength={2000} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={valueEdit?.value.id ? `修改選項 ${valueEdit.value.name}` : `新增「${valueEdit?.group.name ?? ""}」的選項`}
        open={!!valueEdit}
        width={720}
        onCancel={() => setValueEdit(null)}
        onOk={saveValue}
        destroyOnClose
        okButtonProps={{ loading: busy, "data-testid": "opt-value-ok" } as never}
      >
        <Form
          form={vForm}
          layout="vertical"
          preserve={false}
          initialValues={{
            code: valueEdit?.value.code,
            name: valueEdit?.value.name,
            is_default: valueEdit?.value.is_default ?? false,
            note: valueEdit?.value.note ?? "",
          }}
        >
          <Space>
            <Form.Item name="code" label="代碼" rules={[{ required: true, pattern: /^[A-Za-z0-9][A-Za-z0-9_-]*$/, message: "英文字母、數字、- 或 _" }]}>
              <Input maxLength={32} style={{ width: 120 }} placeholder="M15" data-testid="opt-value-code" />
            </Form.Item>
            <Form.Item name="name" label="名稱" rules={[{ required: true }]}>
              <Input maxLength={100} style={{ width: 220 }} placeholder="1.5 kW" data-testid="opt-value-name" />
            </Form.Item>
            <Form.Item name="is_default" valuePropName="checked" label=" ">
              <Checkbox>預設</Checkbox>
            </Form.Item>
          </Space>
          <Form.Item label="對應的 BOM 子件（選到這個選項才會裝）">
            <Select
              mode="multiple"
              showSearch
              optionFilterProp="label"
              placeholder="從機種 BOM 挑子組立、零件或外購件"
              data-testid="opt-value-items"
              value={picked.map((p) => p.key)}
              onChange={(keys: string[]) => {
                setPicked(
                  keys.map((k) => {
                    const old = picked.find((p) => p.key === k);
                    if (old) return old;
                    const c = (cands ?? []).find((x) => ckey(x.kind, x.id) === k)!;
                    return { key: k, kind: c.kind, id: c.id, label: `${c.number} ${c.name}`, quantity_override: null };
                  }),
                );
              }}
              options={(cands ?? []).map((c) => ({
                value: ckey(c.kind, c.id),
                label: `${c.number} ${c.name}`,
                title: c.mapped.join("、"),
              }))}
              optionRender={(o) => {
                const c = (cands ?? []).find((x) => ckey(x.kind, x.id) === o.value)!;
                return (
                  <Space size={4}>
                    <span style={{ paddingLeft: (c.level - 1) * 14 }}>{c.number}</span>
                    <span>{c.name}</span>
                    <Typography.Text type="secondary">
                      {c.quantity} {c.unit}
                    </Typography.Text>
                    {c.mapped.length > 0 && <Tag>{c.mapped.join("、")}</Tag>}
                  </Space>
                );
              }}
            />
          </Form.Item>
          {picked.length > 0 && (
            <Table<PickedItem>
              rowKey="key"
              size="small"
              pagination={false}
              dataSource={picked}
              style={{ marginBottom: 16 }}
              columns={[
                { title: "子件", dataIndex: "label" },
                {
                  title: "覆寫數量（空白用 BOM 數量）",
                  width: 220,
                  render: (_, p) => (
                    <InputNumber
                      size="small"
                      min={0.01}
                      value={p.quantity_override}
                      onChange={(q) => setPicked((ps) => ps.map((x) => (x.key === p.key ? { ...x, quantity_override: q ?? null } : x)))}
                    />
                  ),
                },
              ]}
            />
          )}
          <Form.Item name="note" label="說明">
            <Input maxLength={2000} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={`「${ruleFor?.name ?? ""}」的規則`}
        open={!!ruleFor}
        onCancel={() => setRuleFor(null)}
        onOk={saveRule}
        destroyOnClose
        okButtonProps={{ loading: busy, "data-testid": "opt-rule-ok" } as never}
      >
        <Form form={rForm} layout="vertical" preserve={false} initialValues={{ kind: "requires", note: "" }}>
          <Form.Item name="kind" label="規則">
            <Radio.Group options={(Object.keys(OPTION_RULE) as OptionRuleKind[]).map((k) => ({ value: k, label: OPTION_RULE[k] }))} />
          </Form.Item>
          <Form.Item name="target_value_id" label="對象" rules={[{ required: true, message: "請選對象" }]}>
            <Select
              data-testid="opt-rule-target"
              options={allValues
                .filter((x) => x.v.id !== ruleFor?.id)
                .map((x) => ({ value: x.v.id, label: `${x.g.name}：${x.v.name}` }))}
            />
          </Form.Item>
          <Form.Item name="note" label="原因">
            <Input maxLength={500} placeholder="例如 1.5 kW 扭力大，減速機要用 GB-90" />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}
