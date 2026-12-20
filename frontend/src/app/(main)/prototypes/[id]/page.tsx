"use client";

import { ArrowLeftOutlined, DownloadOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { App, Alert, Badge, Button, Card, Col, Descriptions, Empty, Form, Input, Modal, Popconfirm, Row, Segmented, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import ProtoIssueDrawer, { bomOptions, SeverityTag } from "@/components/ProtoIssueDrawer";
import { IssueTable } from "@/components/ProtoParts";
import {
  api,
  PROTO_BUILD_STATUS,
  PROTO_CATEGORIES,
  PROTO_SEVERITY,
  PROTO_STATUS,
  type ProtoBomRow,
  type ProtoBuild,
  type ProtoIssue,
  type ProtoStatus,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const BOARD: ProtoStatus[] = ["open", "analyzing", "countermeasure", "verifying", "closed"];

function NewIssueModal({
  build,
  path,
  open,
  onClose,
  onSaved,
}: {
  build: ProtoBuild;
  path: string | null;
  open: boolean;
  onClose: () => void;
  onSaved: (i: ProtoIssue) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const bomPath = Form.useWatch("bom_path", form);
  async function ok() {
    const v = await form.validateFields();
    try {
      const i = await api<ProtoIssue>(`/api/prototypes/${build.id}/issues`, {
        method: "POST",
        json: { ...v, bom_path: v.bom_path ?? "", document_id: v.bom_path ? null : (v.document_id?.[0] ?? null) },
      });
      message.success(`已新增 ${i.number}`);
      onSaved(i);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal title={`新增試作問題（${build.code}）`} open={open} onOk={ok} onCancel={onClose} okButtonProps={{ "data-testid": "issue-save" } as never} destroyOnHidden width={680}>
      <Form form={form} layout="vertical" preserve={false} initialValues={{ category: "interference", severity: "B", bom_path: path ?? undefined }}>
        <Form.Item name="title" label="標題" rules={[{ required: true, message: "請填寫標題" }]}>
          <Input maxLength={255} placeholder="例如：軸套與軸承座干涉" data-testid="issue-title" />
        </Form.Item>
        <Form.Item name="description" label="現象">
          <Input.TextArea rows={3} placeholder="在哪個工序、什麼情況下發生" data-testid="issue-desc" />
        </Form.Item>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="category" label="分類">
              <Select options={Object.entries(PROTO_CATEGORIES).map(([value, label]) => ({ value, label }))} data-testid="issue-category" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="severity" label="嚴重度">
              <Select options={Object.entries(PROTO_SEVERITY).map(([value, x]) => ({ value, label: x.label }))} data-testid="issue-severity" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="bom_path" label="BOM 位置（帶入圖號與版次）">
          <Select allowClear showSearch optionFilterProp="label" options={bomOptions(build.bom)} placeholder="不在 BOM（治具、配線…）" data-testid="issue-path" />
        </Form.Item>
        {!bomPath && (
          <Form.Item name="document_id" label="或直接選圖號">
            <DocPicker maxCount={1} />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}

function BomTab({ build, onAdd }: { build: ProtoBuild; onAdd: (path: string) => void }) {
  const user = useCurrentUser();
  return (
    <Table<ProtoBomRow>
      rowKey="path"
      size="small"
      pagination={false}
      dataSource={build.bom ?? []}
      data-testid="proto-bom"
      locale={{ emptyText: "沒有凍結的 BOM（未指定整機組立，或組立沒有 BOM）" }}
      columns={[
        { title: "位置", dataIndex: "path", width: 80 },
        {
          title: "圖號／料號",
          render: (_, r) => (
            <span style={{ paddingLeft: (r.level - 1) * 16 }}>
              {r.document_id ? <Link href={`/documents/${r.document_id}`}>{r.number}</Link> : r.number}
            </span>
          ),
        },
        { title: "名稱", dataIndex: "name" },
        { title: "版次", dataIndex: "revision", width: 60 },
        { title: "數量", dataIndex: "total_quantity", width: 60, align: "right" },
        {
          title: "問題",
          width: 90,
          render: (_, r) =>
            r.issues ? (
              <Space size={4}>
                <Badge count={r.open_issues} showZero={false} color="#d4380d" />
                <Typography.Text type="secondary">共 {r.issues}</Typography.Text>
              </Space>
            ) : null,
        },
        ...(canEdit(user) && build.status !== "closed"
          ? [
              {
                title: "",
                width: 90,
                render: (_: unknown, r: ProtoBomRow) => (
                  <Button size="small" icon={<PlusOutlined />} onClick={() => onAdd(r.path)} data-testid={`bom-add-${r.path}`}>
                    問題
                  </Button>
                ),
              },
            ]
          : []),
      ]}
    />
  );
}

function Board({ rows, onOpen }: { rows: ProtoIssue[]; onOpen: (id: number) => void }) {
  return (
    <Row gutter={8} wrap={false} style={{ overflowX: "auto" }} data-testid="proto-board">
      {BOARD.map((s) => {
        const col = rows.filter((r) => r.status === s);
        return (
          <Col key={s} flex="1 0 200px">
            <Card size="small" title={`${PROTO_STATUS[s].label}（${col.length}）`} styles={{ body: { padding: 8, minHeight: 120, background: "#fafafa" } }}>
              {col.map((r) => (
                <Card key={r.id} size="small" style={{ marginBottom: 8, cursor: "pointer" }} onClick={() => onOpen(r.id)}>
                  <Space size={4} wrap>
                    <SeverityTag s={r.severity} />
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {r.number}
                    </Typography.Text>
                  </Space>
                  <div>{r.title}</div>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {r.document?.full_number ?? ""}
                    {r.assignee ? `・${r.assignee.display_name}` : ""}
                  </Typography.Text>
                </Card>
              ))}
            </Card>
          </Col>
        );
      })}
    </Row>
  );
}

function BuildPage() {
  const { message } = App.useApp();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const search = useSearchParams();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const [b, setB] = useState<ProtoBuild | null>(null);
  const [issues, setIssues] = useState<ProtoIssue[]>([]);
  const [toVerify, setToVerify] = useState<ProtoIssue[]>([]);
  const [view, setView] = useState<"table" | "board">("table");
  const [adding, setAdding] = useState<{ path: string | null } | null>(null);
  const tab = search.get("tab") || "issues";
  const issueId = search.get("issue") ? Number(search.get("issue")) : null;

  const load = useCallback(async () => {
    const [x, rows, tv] = await Promise.all([
      api<ProtoBuild>(`/api/prototypes/${id}`),
      api<ProtoIssue[]>(`/api/prototypes/issues?build_id=${id}`),
      api<ProtoIssue[]>(`/api/prototypes/issues?verify_build_id=${id}`),
    ]);
    setB(x);
    setIssues(rows);
    setToVerify(tv);
  }, [id]);
  useEffect(() => {
    load().catch((e) => message.error((e as Error).message));
  }, [load, message]);

  const go = (params: Record<string, string | null>) => {
    const sp = new URLSearchParams(search.toString());
    for (const [k, v] of Object.entries(params)) (v === null ? sp.delete(k) : sp.set(k, v));
    router.replace(`/prototypes/${id}?${sp}`);
  };

  if (!b) return null;
  async function patch(data: Record<string, unknown>, ok: string) {
    try {
      setB(await api<ProtoBuild>(`/api/prototypes/${id}`, { method: "PATCH", json: data }));
      message.success(ok);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <>
      <Link href="/prototypes">
        <ArrowLeftOutlined /> 試作清單
      </Link>
      <Card
        style={{ marginTop: 8 }}
        title={
          <Space>
            <span data-testid="build-title">
              {b.code} {b.name}
            </span>
            <Tag color={PROTO_BUILD_STATUS[b.status]?.color}>{b.status_label}</Tag>
            <Typography.Text type="secondary">第 {b.seq} 台</Typography.Text>
          </Space>
        }
        extra={
          editor && (
            <Space>
              <Select
                value={b.status}
                style={{ width: 110 }}
                onChange={(v) => patch({ status: v }, "已更新試作狀態")}
                options={Object.entries(PROTO_BUILD_STATUS).map(([value, x]) => ({ value, label: x.label }))}
                data-testid="build-status"
              />
              {b.status !== "closed" && (
                <Button type="primary" icon={<PlusOutlined />} onClick={() => setAdding({ path: null })} data-testid="issue-add">
                  新增問題
                </Button>
              )}
            </Space>
          )
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="整機">
            {b.top_document ? <Link href={`/documents/${b.top_document.id}`}>{b.top_document.full_number} {b.top_document.title}</Link> : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="專案">{b.project?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="期間">
            {b.start_date ?? "—"} ～ {b.finish_date ?? ""}
          </Descriptions.Item>
          <Descriptions.Item label="凍結 BOM">{b.bom_label || "—"}</Descriptions.Item>
          <Descriptions.Item label="問題">
            共 {b.counts.total}，未結 {b.counts.open}（A {b.counts.open_by_severity.A}／B {b.counts.open_by_severity.B}／C {b.counts.open_by_severity.C}）
          </Descriptions.Item>
          <Descriptions.Item label="結案率">{b.counts.closed_rate !== null ? `${b.counts.closed_rate}%` : "—"}</Descriptions.Item>
        </Descriptions>
        {!!b.bom_changed && (
          <Alert
            type="info"
            showIcon
            style={{ marginTop: 8 }}
            message={`凍結後整機 BOM 已有 ${b.bom_changed} 處不同（圖號、版次或數量）。`}
            action={
              editor && b.status !== "closed" ? (
                <Popconfirm
                  title="用目前的 BOM 重新凍結？既有問題的位置不變。"
                  onConfirm={async () => {
                    try {
                      setB(await api<ProtoBuild>(`/api/prototypes/${id}/freeze`, { method: "POST" }));
                      message.success("已重新凍結 BOM");
                    } catch (e) {
                      message.error((e as Error).message);
                    }
                  }}
                >
                  <Button size="small" icon={<ReloadOutlined />}>
                    重新凍結
                  </Button>
                </Popconfirm>
              ) : undefined
            }
          />
        )}
      </Card>
      <Card style={{ marginTop: 16 }}>
        <Tabs
          activeKey={tab}
          onChange={(k) => go({ tab: k })}
          items={[
            {
              key: "issues",
              label: `問題（${issues.length}）`,
              children: (
                <>
                  <Space style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
                    <Segmented
                      value={view}
                      onChange={(v) => setView(v as "table" | "board")}
                      options={[
                        { value: "table", label: "表格" },
                        { value: "board", label: "看板" },
                      ]}
                    />
                    <Button icon={<DownloadOutlined />} href={`/api/prototypes/issues.xlsx?build_id=${id}`}>
                      匯出 Excel
                    </Button>
                  </Space>
                  {view === "table" ? (
                    <IssueTable rows={issues} onOpen={(x) => go({ issue: String(x) })} showBuild={false} testid="build-issues" />
                  ) : (
                    <Board rows={issues} onOpen={(x) => go({ issue: String(x) })} />
                  )}
                </>
              ),
            },
            { key: "bom", label: "凍結 BOM", children: <BomTab build={b} onAdd={(path) => setAdding({ path })} /> },
            {
              key: "verify",
              label: (
                <Badge count={toVerify.filter((x) => x.status !== "closed").length} size="small" offset={[8, -2]}>
                  在這台驗證
                </Badge>
              ),
              children: toVerify.length ? (
                <IssueTable rows={toVerify} onOpen={(x) => go({ issue: String(x) })} testid="build-verify" />
              ) : (
                <Empty description="沒有排到這一台驗證的問題（新增試作時可勾選帶入前一台的對策中、待驗證問題）" />
              ),
            },
          ]}
        />
      </Card>
      {adding && (
        <NewIssueModal
          build={b}
          path={adding.path}
          open
          onClose={() => setAdding(null)}
          onSaved={(i) => {
            setAdding(null);
            load();
            go({ issue: String(i.id), tab: "issues" });
          }}
        />
      )}
      <ProtoIssueDrawer issueId={issueId} build={b} onClose={() => go({ issue: null })} onChanged={() => load()} />
    </>
  );
}

export default function Page() {
  return (
    <Suspense>
      <BuildPage />
    </Suspense>
  );
}
