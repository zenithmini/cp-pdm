"use client";

import { ArrowLeftOutlined, CheckOutlined, EditOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Dropdown, Grid, Popconfirm, Row, Space, Spin, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CancelModal, CheckModal, MachinesModal, ProjectModal, StageModal } from "@/components/sales/OrderActions";
import OrderForm, { ScanView } from "@/components/sales/OrderForm";
import RequestForm from "@/components/sales/RequestForm";
import { Events, RiskTag, SalesFiles } from "@/components/sales/shared";
import { api } from "@/lib/api";
import { CHECK, daysText, REQUEST_STATUS, STAGE_STATUS, type Order, type OrderLine, type OrderStage } from "@/lib/sales";
import { can, useCurrentUser } from "@/lib/session";

type Open = "" | "edit" | "wrong" | "project" | "machines" | "cancel" | "request";

/** 訂單明細：業務看的是「做到哪裡、來不來得及」，設計部在同一頁回報進度與改單。 */
export default function OrderDetail({ id, onBack, onChanged }: { id: number; onBack: () => void; onChanged: () => void }) {
  const user = useCurrentUser();
  const { message, modal } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [o, setO] = useState<Order | null>(null);
  const [open, setOpen] = useState<Open>("");
  const [stage, setStage] = useState<OrderStage | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<Order>(`/api/sales-orders/${id}`)
      .then(setO)
      .catch((e) => {
        message.error((e as Error).message);
        onBack();
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, message]);
  useEffect(() => {
    setO(null);
    load();
  }, [load]);

  const set = (x: Order) => {
    setO(x);
    setOpen("");
    setStage(null);
    onChanged();
  };
  async function call(path: string, method: string, json: unknown, ok: string) {
    setBusy(true);
    try {
      set(await api<Order>(`/api/sales-orders/${id}/${path}`, { method, json }));
      message.success(ok);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  if (!o) return <Spin />;
  const c = o.can;
  const scans = o.files.filter((f) => f.scan && f.inline);
  const menu = [
    ...(c.stages ? [{ key: "replan", label: "依交期重算預定日" }] : []),
    ...(c.cancel ? [{ key: "cancel", label: "取消訂單", danger: true }] : []),
    ...(c.delete ? [{ key: "delete", label: "刪除（重複登錄時）", danger: true }] : []),
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="so-detail">
      <Card
        title={
          <Space wrap size={8} style={{ padding: "8px 0", whiteSpace: "normal" }}>
            <Button type="text" size="small" icon={<ArrowLeftOutlined />} aria-label="回到訂單清單" onClick={onBack} />
            <span>{o.number}</span>
            <span>{o.customer}</span>
            <RiskTag o={o} />
            {o.status === "open" && <Tag color={CHECK[o.check_status].color}>{o.check_label}</Tag>}
          </Space>
        }
        extra={
          wide && (
            <Space>
              {c.request && <Button onClick={() => setOpen("request")}>開需求單</Button>}
              {c.edit && (
                <Button icon={<EditOutlined />} onClick={() => setOpen("edit")} data-testid="so-edit">
                  修改
                </Button>
              )}
              {c.restore && (
                <Popconfirm title="恢復這張訂單？" onConfirm={() => call("restore", "POST", undefined, "已恢復")}>
                  <Button>恢復訂單</Button>
                </Popconfirm>
              )}
              {menu.length > 0 && <More menu={menu} onPick={pick} />}
            </Space>
          )
        }
      >
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          {o.status === "open" && o.reasons.length > 0 && (
            <Alert type={o.risk === "late" ? "error" : "warning"} showIcon message={o.risk_label} description={o.reasons.map((x) => <div key={x}>{x}</div>)} data-testid="so-risk" />
          )}
          {o.check_status === "wrong" && o.status === "open" && (
            <Alert
              type="warning"
              showIcon
              message="業務回報要修改"
              description={<span style={{ whiteSpace: "pre-wrap" }}>{o.check_note}</span>}
              action={
                c.edit && (
                  <Button size="small" onClick={() => setOpen("edit")}>
                    去修改
                  </Button>
                )
              }
            />
          )}
          {c.check && o.check_status === "pending" && (
            <Alert
              type="info"
              showIcon
              message="請對照藍單核對內容"
              description={
                <Space wrap style={{ marginTop: 8 }}>
                  <Button type="primary" icon={<CheckOutlined />} loading={busy} onClick={() => call("check", "POST", { ok: true }, "已核對")} data-testid="so-check-ok">
                    內容正確
                  </Button>
                  <Button onClick={() => setOpen("wrong")} data-testid="so-check-wrong">
                    有誤，要修改
                  </Button>
                </Space>
              }
            />
          )}
          {!wide && (
            <Space wrap>
              {c.request && <Button onClick={() => setOpen("request")}>開需求單</Button>}
              {c.edit && (
                <Button icon={<EditOutlined />} onClick={() => setOpen("edit")}>
                  修改
                </Button>
              )}
              {c.restore && <Button onClick={() => call("restore", "POST", undefined, "已恢復")}>恢復訂單</Button>}
              {menu.length > 0 && <More menu={menu} onPick={pick} />}
            </Space>
          )}
          <Descriptions
            size="small"
            column={{ xs: 1, sm: 2, lg: 4 }}
            items={[
              {
                key: "due",
                label: "交期",
                children: (
                  <span>
                    <strong>{o.due_on}</strong>
                    {o.days_left !== null && <Typography.Text type={o.days_left < 0 ? "danger" : "secondary"}>（{daysText(o.days_left)}）</Typography.Text>}
                  </span>
                ),
              },
              { key: "exp", label: o.shipped_on ? "出貨日" : "預計出貨日", children: o.shipped_on ?? o.expected_on ?? "同交期" },
              { key: "sales", label: "負責業務", children: o.sales?.display_name ?? "—" },
              { key: "ord", label: "接單日", children: o.ordered_on },
              { key: "need", label: "圖面", children: o.design_label },
              {
                key: "prj",
                label: "專案",
                children: o.project ? (
                  <Link href={`/projects/${o.project.id}?tab=tasks`}>{o.project.code}</Link>
                ) : c.project ? (
                  <Button size="small" onClick={() => setOpen("project")} data-testid="so-project">
                    建立專案
                  </Button>
                ) : (
                  "—"
                ),
              },
              ...(o.inquiry ? [{ key: "inq", label: "詢價", children: <Link href={`/inquiries/${o.inquiry.id}`}>{o.inquiry.number}</Link> }] : []),
              ...(o.check_status === "ok" && c.check ? [{ key: "chg", label: "客戶要改單", children: <Typography.Link onClick={() => setOpen("wrong")}>回報設計部</Typography.Link> }] : []),
            ]}
          />
        </Space>
      </Card>

      <Card size="small" title="進度" styles={{ body: { padding: wide ? 0 : 12 } }}>
        {wide ? (
          <Table<OrderStage>
            rowKey="key"
            size="middle"
            pagination={false}
            dataSource={o.stages}
            columns={[
              { title: "階段", width: 110, render: (_, s) => <strong>{s.label}</strong> },
              { title: "狀態", width: 150, render: (_, s) => <StageState s={s} /> },
              { title: "預定日", width: 170, render: (_, s) => <Planned s={s} /> },
              { title: "完成日", width: 120, render: (_, s) => s.done_on ?? "—" },
              {
                title: "說明",
                render: (_, s) => (
                  <>
                    {s.note && <div style={{ whiteSpace: "pre-wrap" }}>{s.note}</div>}
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {s.source}
                      {s.manual && !s.inferred && s.updated_by && `（${s.updated_by}）`}
                    </Typography.Text>
                  </>
                ),
              },
              ...(c.stages
                ? [
                    {
                      title: "",
                      width: 100,
                      render: (_: unknown, s: OrderStage) =>
                        s.status !== "skip" && (
                          <Button size="small" onClick={() => setStage(s)} data-testid={`so-stage-${s.key}`}>
                            {s.can_report ? "回報" : "備註"}
                          </Button>
                        ),
                    },
                  ]
                : []),
            ]}
          />
        ) : (
          <Space direction="vertical" size={12} style={{ width: "100%" }}>
            {o.stages.map((s) => (
              <div key={s.key} style={{ borderBottom: "1px solid #E9EBED", paddingBottom: 8 }}>
                <Space style={{ width: "100%", justifyContent: "space-between" }}>
                  <strong>{s.label}</strong>
                  <StageState s={s} />
                </Space>
                <div>
                  {s.done_on ? `${s.done_on} 完成` : <Planned s={s} prefix="預定 " />}
                  {s.note && <div style={{ whiteSpace: "pre-wrap" }}>{s.note}</div>}
                </div>
                {c.stages && s.status !== "skip" && (
                  <Button size="small" style={{ marginTop: 4 }} onClick={() => setStage(s)}>
                    {s.can_report ? "回報" : "備註"}
                  </Button>
                )}
              </div>
            ))}
          </Space>
        )}
      </Card>

      <Row gutter={[16, 16]}>
        <Col xs={24} xl={scans.length ? 14 : 24}>
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Card size="small" title="訂單內容">
              <Table<OrderLine>
                rowKey={(l) => l.id!}
                size="small"
                pagination={false}
                dataSource={o.lines}
                scroll={{ x: 480 }}
                columns={[
                  {
                    title: "機型／品名",
                    render: (_, l) => (
                      <>
                        <strong>{l.model}</strong> {l.accessory && <Tag>配件</Tag>}
                        {l.spec && <div style={{ whiteSpace: "pre-wrap" }}>{l.spec}</div>}
                      </>
                    ),
                  },
                  { title: "數量", width: 60, dataIndex: "quantity" },
                  { title: "圖號／料號", width: 150, render: (_, l) => (l.document ? <Link href={`/documents/${l.document.id}`}>{l.part_no}</Link> : l.part_no || "—") },
                ]}
              />
              {o.special && (
                <div style={{ marginTop: 12 }}>
                  <Typography.Text type="secondary">特殊要求</Typography.Text>
                  <div style={{ whiteSpace: "pre-wrap" }}>{o.special}</div>
                </div>
              )}
            </Card>

            <Card
              size="small"
              title={`機台（${o.machines.length}／${o.quantity}）`}
              extra={
                c.machines && (
                  <Button size="small" icon={<PlusOutlined />} onClick={() => setOpen("machines")} data-testid="so-machines">
                    建立或連結
                  </Button>
                )
              }
            >
              {o.machines.length ? (
                <Table
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={o.machines}
                  scroll={{ x: 480 }}
                  columns={[
                    { title: "序號", render: (_, m) => (m.visible ? <Link href={`/machines/${m.id}`}>{m.serial}</Link> : m.serial) },
                    { title: "機種", dataIndex: "model" },
                    { title: "組裝", width: 90, render: (_, m) => STAGE_STATUS[m.assembly].label },
                    { title: "檢驗", width: 90, render: (_, m) => STAGE_STATUS[m.inspection].label },
                    { title: "出貨", width: 110, render: (_, m) => (m.status === "retired" ? "已報廢" : (m.shipped_on ?? "—")) },
                  ]}
                />
              ) : (
                <Typography.Text type="secondary">
                  還沒有機台。{c.machines ? "建立後，組裝、檢驗與出貨的進度會自動帶回這裡。" : ""}
                </Typography.Text>
              )}
            </Card>

            {o.requests.length > 0 && (
              <Card size="small" title={`相關需求單（${o.requests.length}）`}>
                {o.requests.map((r) => (
                  <div key={r.id} style={{ padding: "4px 0" }}>
                    <Link href={`/sales-requests?id=${r.id}`}>{r.number}</Link> {r.kind}　{r.title} <Tag color={REQUEST_STATUS[r.status].color}>{r.status_label}</Tag>
                  </div>
                ))}
              </Card>
            )}
            <Card size="small">
              <Space direction="vertical" size={16} style={{ width: "100%" }}>
                <SalesFiles files={o.files} base={`/api/sales-orders/${o.id}`} canAdd={c.edit} onChanged={load} />
                <Events events={o.events} />
              </Space>
            </Card>
          </Space>
        </Col>
        {scans.length > 0 && (
          <Col xs={24} xl={10}>
            <Card size="small" title="藍單">
              <ScanView url={`/api/sales-requests/files/${scans[0].id}`} name={scans[0].name} image={scans[0].image} />
            </Card>
          </Col>
        )}
      </Row>

      <StageModal order={o} stage={stage} onClose={() => setStage(null)} onDone={set} />
      <ProjectModal order={o} open={open === "project"} onClose={() => setOpen("")} onDone={set} />
      <MachinesModal order={o} open={open === "machines"} onClose={() => setOpen("")} onDone={set} />
      <CheckModal order={o} open={open === "wrong"} onClose={() => setOpen("")} onDone={set} />
      <CancelModal order={o} open={open === "cancel"} onClose={() => setOpen("")} onDone={set} />
      <OrderForm open={open === "edit"} editing={o} onClose={() => setOpen("")} onSaved={set} />
      {can(user, "sales", "edit") && (
        <RequestForm
          open={open === "request"}
          preset={{ order: { id: o.id, number: o.number, customer: o.customer } }}
          onClose={() => setOpen("")}
          onSaved={() => {
            setOpen("");
            load();
          }}
        />
      )}
    </Space>
  );

  function pick(key: string) {
    if (key === "cancel") setOpen("cancel");
    if (key === "replan")
      modal.confirm({
        title: "依交期重算各階段預定日？",
        content: "手動調整過的預定日也會一起重算。",
        okText: "重算",
        onOk: () => call("replan", "POST", undefined, "已重算"),
      });
    if (key === "delete")
      modal.confirm({
        title: `刪除訂單 ${o!.number}？`,
        content: "只在重複登錄時使用，刪除後無法復原。客戶取消訂單請用「取消訂單」。",
        okText: "刪除",
        okButtonProps: { danger: true },
        onOk: async () => {
          try {
            await api(`/api/sales-orders/${id}`, { method: "DELETE" });
            message.success("已刪除");
            onChanged();
            onBack();
          } catch (e) {
            message.error((e as Error).message);
          }
        },
      });
  }
}

function More({ menu, onPick }: { menu: { key: string; label: string; danger?: boolean }[]; onPick: (key: string) => void }) {
  return (
    <Dropdown menu={{ items: menu, onClick: ({ key }) => onPick(key) }} trigger={["click"]}>
      <Button data-testid="so-more">更多</Button>
    </Dropdown>
  );
}

function StageState({ s }: { s: OrderStage }) {
  const st = STAGE_STATUS[s.status];
  return (
    <Space size={4} wrap>
      <Tooltip title={s.inferred ? s.source : undefined}>
        <Tag color={st.color} style={{ marginRight: 0 }}>
          {st.label}
        </Tag>
      </Tooltip>
      {s.count && s.count.total > 0 && (s.count.total > 1 || s.key === "design") && s.status !== "skip" && (
        <span>
          {s.count.done}／{s.count.total} {s.key === "design" ? "項" : "台"}
        </span>
      )}
    </Space>
  );
}

function Planned({ s, prefix = "" }: { s: OrderStage; prefix?: string }) {
  if (!s.planned_on) return <>—</>;
  return (
    <span>
      {prefix}
      {s.planned_on}
      {s.late_days > 0 && <Typography.Text type="danger">　超過 {s.late_days} 天</Typography.Text>}
    </span>
  );
}
