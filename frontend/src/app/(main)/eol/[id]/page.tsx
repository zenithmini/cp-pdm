"use client";

import { ArrowLeftOutlined, DownloadOutlined, LinkOutlined, PlusOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  DatePicker,
  Descriptions,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import { DaysLeft } from "@/components/PartLifecycleCard";
import {
  api,
  DOC_STATES,
  EOL_CASE_STATUS,
  EOL_DECISION,
  MACHINE_STATUS_COLOR,
  type ECNBrief,
  type EolCase,
  type EolDecision,
  type User,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function EolCasePage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  const { message, modal } = App.useApp();
  const [c, setC] = useState<EolCase | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [ecns, setEcns] = useState<ECNBrief[]>([]);
  const [linking, setLinking] = useState(false);
  const [linkId, setLinkId] = useState<number | undefined>();
  const [closing, setClosing] = useState(false);
  const [closeNote, setCloseNote] = useState("");
  const [form] = Form.useForm();
  const decision: EolDecision | undefined = Form.useWatch("decision", form);

  const apply = useCallback(
    (x: EolCase) => {
      setC(x);
      form.setFieldsValue({
        decision: x.decision || undefined,
        alt_part_id: x.alt_part?.id,
        last_buy_qty: x.last_buy_qty,
        owner_id: x.owner?.id,
        due_date: x.due_date ? dayjs(x.due_date) : null,
        note: x.note,
      });
    },
    [form],
  );

  const load = useCallback(async () => apply(await api<EolCase>(`/api/eol-cases/${id}`)), [id, apply]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
    api<User[]>("/api/users")
      .then((u) => setUsers(u.filter((x) => x.is_active)))
      .catch(() => undefined);
  }, [load, message]);

  if (!c) return <Spin />;
  const editable = canEdit(user);
  const open = c.status !== "closed";
  const imp = c.impact!;

  async function save() {
    const v = form.getFieldsValue();
    try {
      apply(
        await api<EolCase>(`/api/eol-cases/${id}`, {
          method: "PUT",
          json: {
            decision: v.decision ?? "",
            alt_part_id: v.alt_part_id ?? null,
            last_buy_qty: v.last_buy_qty ?? null,
            owner_id: v.owner_id ?? null,
            due_date: v.due_date ? v.due_date.format("YYYY-MM-DD") : null,
            note: v.note ?? "",
          },
        }),
      );
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function post(path: string, json: unknown, ok: string) {
    try {
      apply(await api<EolCase>(`/api/eol-cases/${id}/${path}`, { method: "POST", json }));
      message.success(ok);
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  }

  function createEcn() {
    const docs = imp.assemblies.filter((a) => a.state === "released");
    modal.confirm({
      title: "開 ECN",
      content: docs.length ? (
        <div>
          用直接用到 {c!.part.part_number} 的已發行組立開 ECN：
          <ul style={{ paddingLeft: 18, margin: "8px 0 0" }}>
            {docs.map((d) => (
              <li key={d.id}>
                {d.number} {d.title}
              </li>
            ))}
          </ul>
        </div>
      ) : (
        "沒有已發行的組立用到這個料號。"
      ),
      okText: "開 ECN",
      okButtonProps: { disabled: !docs.length, "data-testid": "eol-ecn-ok" } as never,
      onOk: async () => {
        try {
          const r = await api<{ ecn: { id: number; number: string }; case: EolCase }>(`/api/eol-cases/${id}/ecn`, { method: "POST", json: {} });
          apply(r.case);
          message.success(`已開立 ${r.ecn.number}`);
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  }

  async function unlink(ecnId: number) {
    try {
      apply(await api<EolCase>(`/api/eol-cases/${id}/ecns/${ecnId}`, { method: "DELETE" }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/eol">
        <ArrowLeftOutlined /> 回停產管理
      </Link>
      <Card
        title={
          <Space wrap>
            <span>{c.number}</span>
            <span>
              {c.part.part_number} {c.part.name}
            </span>
            <LifecycleTag lifecycle={c.part.lifecycle} showActive />
            <Tag color={EOL_CASE_STATUS[c.status].color} data-testid="eol-status-tag">
              {EOL_CASE_STATUS[c.status].label}
            </Tag>
          </Space>
        }
        extra={
          <Space>
            <Button icon={<DownloadOutlined />} href={`/api/eol-cases/${id}/impact.xlsx`}>
              匯出影響範圍
            </Button>
            {editable && open && (
              <Button type="primary" onClick={() => setClosing(true)} data-testid="eol-close">
                結案
              </Button>
            )}
            {editable && !open && (
              <Button
                onClick={() => {
                  let reason = "";
                  modal.confirm({
                    title: "重開處理案",
                    content: <Input.TextArea rows={2} placeholder="重開原因" onChange={(e) => (reason = e.target.value)} />,
                    okText: "重開",
                    onOk: async () => {
                      if (!(await post("reopen", { reason }, "已重開"))) throw new Error();
                    },
                  });
                }}
              >
                重開
              </Button>
            )}
          </Space>
        }
      >
        {c.part_restored && <Alert type="info" showIcon style={{ marginBottom: 12 }} message="料號已改回量產或不建議新設計，請確認這個處理案是否還需要。" />}
        <Descriptions column={{ xs: 1, md: 2, xl: 3 }} size="small">
          <Descriptions.Item label="料號">
            <Link href={`/parts/${c.part.id}`}>{c.part.part_number}</Link>
            {c.part.model_no ? `（${c.part.manufacturer} ${c.part.model_no}）` : ""}
          </Descriptions.Item>
          <Descriptions.Item label="最後採購日">
            {c.lifecycle?.last_buy_date ?? "—"}
          </Descriptions.Item>
          <Descriptions.Item label="停產日">{c.lifecycle?.obsolete_date ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="預定處理日">
            {c.due_date ?? "—"} {open && <DaysLeft days={c.days_left} testid="eol-case-days" />}
          </Descriptions.Item>
          <Descriptions.Item label="通知來源">{c.lifecycle?.lifecycle_source || "—"}</Descriptions.Item>
          <Descriptions.Item label="建立">
            {c.created_by?.display_name ?? "—"}・{dayjs(c.created_at).format("YYYY-MM-DD")}
          </Descriptions.Item>
          {c.closed_at && (
            <Descriptions.Item label="結案">
              {c.closed_by?.display_name}・{dayjs(c.closed_at).format("YYYY-MM-DD")}
            </Descriptions.Item>
          )}
          <Descriptions.Item label="影響" span={3}>
            <span data-testid="eol-impact">
              {imp.counts.assemblies} 個組立、{imp.counts.tops} 個機種、{imp.counts.projects} 個專案、已出貨機台 {imp.counts.machines} 台（共{" "}
              {imp.counts.machine_quantity} 個）、組裝中 {imp.counts.building} 台
            </span>
          </Descriptions.Item>
          {(imp.spare_models?.length ?? 0) > 0 && (
            <Descriptions.Item label="備品需求" span={3}>
              <span data-testid="eol-spares">
                已出貨機台用量 {imp.counts.machine_quantity} 個，備品建議 {imp.counts.spare_quantity ?? 0} 個（列為備品的機種：
                {imp.spare_models!.map((m, i) => (
                  <span key={m.id}>
                    {i > 0 && "、"}
                    <Link href={`/documents/${m.id}?tab=spares`}>{m.number}</Link> {m.rule_text}
                  </span>
                ))}
                ）
              </span>
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      <Card title="處理決定">
        <Form form={form} layout="vertical" disabled={!editable || !open}>
          <Space wrap align="start">
            <Form.Item name="decision" label="決定" style={{ width: 180 }}>
              <Select
                allowClear
                data-testid="eol-decision"
                options={(Object.keys(EOL_DECISION) as EolDecision[]).map((k) => ({ value: k, label: EOL_DECISION[k] }))}
              />
            </Form.Item>
            <Form.Item name="alt_part_id" label="改用替代料" style={{ width: 280 }}>
              <Select
                allowClear
                data-testid="eol-alt"
                placeholder={c.alternates?.length ? "選替代料" : "料號頁還沒有登記替代料"}
                options={(c.alternates ?? []).map((a) => ({
                  value: a.part.id,
                  label: `${a.part.part_number} ${a.part.name}（${a.compatibility_label}${a.verified ? "，已驗證" : ""}）`,
                }))}
              />
            </Form.Item>
            <Form.Item
              name="last_buy_qty"
              label="一次採購量"
              style={{ width: 150 }}
              tooltip={`已出貨機台共用 ${imp.counts.machine_quantity} 個${imp.counts.spare_quantity ? `，備品建議 ${imp.counts.spare_quantity} 個` : ""}，可作為一次採購量參考`}
            >
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
            <Form.Item name="owner_id" label="負責人" style={{ width: 160 }}>
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                options={users.map((u) => ({ value: u.id, label: u.display_name }))}
              />
            </Form.Item>
            <Form.Item name="due_date" label="預定處理日">
              <DatePicker />
            </Form.Item>
          </Space>
          <Form.Item name="note" label="說明">
            <Input.TextArea rows={3} maxLength={4000} />
          </Form.Item>
          {decision === "replace" && !c.alternates?.length && (
            <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="請先到外購件頁登記替代料。" />
          )}
          {editable && open && (
            <Button type="primary" onClick={save} data-testid="eol-save">
              儲存
            </Button>
          )}
        </Form>
      </Card>

      <Card
        title="ECN"
        extra={
          editable &&
          open && (
            <Space>
              <Button
                icon={<LinkOutlined />}
                onClick={() => {
                  setLinking(true);
                  api<ECNBrief[]>("/api/changes/ecn?limit=200")
                    .then(setEcns)
                    .catch(() => undefined);
                }}
              >
                連結既有 ECN
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={createEcn} data-testid="eol-ecn">
                開 ECN
              </Button>
            </Space>
          )
        }
      >
        <Table
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={c.ecns}
          locale={{ emptyText: "還沒有 ECN" }}
          columns={[
            {
              title: "ECN",
              width: 130,
              render: (_, e) => (
                <Link href={`/changes/ecn/${e.id}`} data-testid={`eol-ecn-${e.number}`}>
                  {e.number}
                </Link>
              ),
            },
            { title: "標題", dataIndex: "title" },
            {
              title: "狀態",
              width: 110,
              render: (_, e) => (e.status === "closed" ? <Tag>已結案</Tag> : e.executed ? <Tag color="blue">已執行</Tag> : <Tag color="orange">進行中</Tag>),
            },
            ...(editable && open
              ? [
                  {
                    title: "",
                    width: 80,
                    render: (_: unknown, e: { id: number }) => (
                      <Button size="small" type="link" onClick={() => unlink(e.id)}>
                        解除
                      </Button>
                    ),
                  },
                ]
              : []),
          ]}
        />
      </Card>

      <Card title="影響範圍">
        <Tabs
          items={[
            {
              key: "assemblies",
              label: `直接用到的組立（${imp.assemblies.length}）`,
              children: (
                <Table
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={imp.assemblies}
                  columns={[
                    { title: "圖號", render: (_, d) => <Link href={`/documents/${d.id}?tab=bom`}>{d.number}</Link> },
                    { title: "名稱", dataIndex: "title" },
                    { title: "狀態", width: 90, render: (_, d) => DOC_STATES[d.state]?.label ?? d.state },
                    { title: "數量", width: 80, align: "right", render: (_, d) => `${d.quantity} ${d.unit}` },
                  ]}
                />
              ),
            },
            {
              key: "tops",
              label: `機種（頂層組立 ${imp.tops.length}）`,
              children: (
                <Table
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={imp.tops}
                  columns={[
                    { title: "圖號", render: (_, d) => <Link href={`/documents/${d.id}`}>{d.number}</Link> },
                    { title: "名稱", dataIndex: "title" },
                    { title: "狀態", width: 90, render: (_, d) => DOC_STATES[d.state]?.label ?? d.state },
                  ]}
                />
              ),
            },
            {
              key: "projects",
              label: `專案（${imp.projects.length}）`,
              children: (
                <Table
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={imp.projects}
                  columns={[
                    { title: "代號", dataIndex: "code", width: 140 },
                    { title: "名稱", dataIndex: "name" },
                  ]}
                />
              ),
            },
            {
              key: "machines",
              label: `已出貨機台（${imp.machines.length}）`,
              children: (
                <>
                  <Table
                    rowKey="id"
                    size="small"
                    pagination={false}
                    dataSource={imp.machines}
                    onRow={(m) => ({ onClick: () => router.push(`/machines/${m.id}`), style: { cursor: "pointer" } })}
                    columns={[
                      { title: "序號", render: (_, m) => <Link href={`/machines/${m.id}`}>{m.serial}</Link> },
                      { title: "機種", render: (_, m) => (m.model ? `${m.model.doc_number} ${m.model.title}` : "—") },
                      { title: "客戶", dataIndex: "customer" },
                      {
                        title: "狀態",
                        width: 100,
                        render: (_, m) => <Tag color={MACHINE_STATUS_COLOR[m.status]}>{m.status_label}</Tag>,
                      },
                      { title: "出貨日", width: 110, render: (_, m) => m.shipped_on ?? "—" },
                      { title: "用量", width: 70, align: "right", dataIndex: "quantity" },
                    ]}
                  />
                  {imp.building.length > 0 && (
                    <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
                      組裝中：{imp.building.map((m) => m.serial).join("、")}
                    </Typography.Paragraph>
                  )}
                </>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title="結案"
        open={closing}
        onCancel={() => setClosing(false)}
        okText="結案"
        okButtonProps={{ "data-testid": "eol-close-ok" } as never}
        onOk={async () => {
          if (await post("close", { note: closeNote }, "已結案")) {
            setClosing(false);
            setCloseNote("");
          }
        }}
      >
        <Typography.Paragraph>
          決定：{c.decision_label || "（還沒填，請先儲存處理決定）"}
          {c.alt_part ? `，改用 ${c.alt_part.part_number} ${c.alt_part.name}` : ""}
          {c.last_buy_qty ? `，一次採購 ${c.last_buy_qty}` : ""}
        </Typography.Paragraph>
        <Input.TextArea rows={2} placeholder="結案說明（選填）" value={closeNote} onChange={(e) => setCloseNote(e.target.value)} />
      </Modal>

      <Modal
        title="連結既有 ECN"
        open={linking}
        onCancel={() => setLinking(false)}
        okText="連結"
        okButtonProps={{ disabled: !linkId }}
        onOk={async () => {
          if (await post("ecns", { ecn_id: linkId }, "已連結")) {
            setLinking(false);
            setLinkId(undefined);
          }
        }}
      >
        <Select
          showSearch
          optionFilterProp="label"
          style={{ width: "100%" }}
          value={linkId}
          onChange={setLinkId}
          options={ecns.filter((e) => !c.ecns.some((x) => x.id === e.id)).map((e) => ({ value: e.id, label: `${e.number} ${e.title}` }))}
        />
      </Modal>
    </Space>
  );
}
