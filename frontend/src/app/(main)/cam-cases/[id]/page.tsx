"use client";

import { CalculatorOutlined, CopyOutlined, DeleteOutlined, EditOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Empty, List, Popconfirm, Row, Space, Spin, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { CamAiPanel, CamChecksCard } from "@/components/CamAi";
import CamCaseModal, { CAM_GROUPS } from "@/components/CamCaseModal";
import { VERDICT_COLOR } from "@/components/CamShared";
import { api, type CamCaseDetail, type CamMeta, type CamRelated, type CamSimilar } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function CamCasePage() {
  const { message } = App.useApp();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  const editor = canEdit(user);
  const [c, setC] = useState<CamCaseDetail | null>(null);
  const [meta, setMeta] = useState<CamMeta | null>(null);
  const [related, setRelated] = useState<CamRelated | null>(null);
  const [similar, setSimilar] = useState<CamSimilar | null>(null);
  const [modal, setModal] = useState<"edit" | "copy" | null>(null);

  const load = useCallback(async () => {
    try {
      setC(await api<CamCaseDetail>(`/api/cam-cases/${id}`));
      api<CamRelated>(`/api/cam-cases/${id}/related`).then(setRelated).catch(() => {});
      api<CamSimilar>(`/api/cam-cases/${id}/similar`).then(setSimilar).catch(() => {});
    } catch (e) {
      message.error((e as Error).message);
    }
  }, [id, message]);
  useEffect(() => {
    api<CamMeta>("/api/cam-cases/meta").then(setMeta).catch(() => {});
    load();
  }, [load]);

  if (!c || !meta) return <Spin />;
  const fields = Object.fromEntries(meta.fields.map((f) => [f.key, f]));
  const val = (k: string) => {
    const v = c[k];
    if (v === null || v === undefined || v === "") return <Typography.Text type="secondary">—</Typography.Text>;
    return `${v}${fields[k]?.unit && fields[k].type !== "str" ? ` ${fields[k].unit}` : ""}`;
  };
  const skip = (k: string) => (c.cam_type === "index" ? ["z", "starts", "roller_w", "wrap"].includes(k) : ["stops", "theta_h"].includes(k));

  async function remove() {
    try {
      await api(`/api/cam-cases/${id}`, { method: "DELETE" });
      router.push("/cam-cases");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <Link href="/cam-cases">凸輪案例庫</Link>/<span>{c.number}</span>
            <span>{c.title}</span>
            <Tag color={VERDICT_COLOR[c.verdict]} data-testid="cam-verdict-tag">
              {c.verdict_label}
            </Tag>
          </Space>
        }
        extra={
          <Space wrap>
            <Link href={`/mech-calc?${c.calc_query}`}>
              <Button icon={<CalculatorOutlined />} data-testid="cam-to-calc">
                帶進凸輪計算
              </Button>
            </Link>
            {editor && (
              <>
                <Button icon={<CopyOutlined />} onClick={() => setModal("copy")}>
                  複製成新案例
                </Button>
                <Button type="primary" icon={<EditOutlined />} onClick={() => setModal("edit")} data-testid="cam-edit">
                  編輯
                </Button>
                <Popconfirm title="刪除這筆案例？" onConfirm={remove}>
                  <Button danger icon={<DeleteOutlined />} />
                </Popconfirm>
              </>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="型式">{c.cam_type_label}</Descriptions.Item>
          <Descriptions.Item label="軸">{c.axis_label}</Descriptions.Item>
          <Descriptions.Item label="狀態">{c.status_label}</Descriptions.Item>
          <Descriptions.Item label="機種">{c.model ? <Link href={`/documents/${c.model.id}`}>{`${c.model.number} ${c.model.title}`}</Link> : "—"}</Descriptions.Item>
          <Descriptions.Item label="專案">{c.project ? `${c.project.code} ${c.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="滾子料號">{c.roller_part ? `${c.roller_part.part_number} ${c.roller_part.name}` : "—"}</Descriptions.Item>
        </Descriptions>
        {c.summary && (
          <Alert type={c.verdict === "issue" ? "warning" : "info"} showIcon message="經驗摘要" description={<span style={{ whiteSpace: "pre-wrap" }}>{c.summary}</span>} />
        )}
      </Card>

      <CamAiPanel c={c} editor={editor} onApplied={load} />

      <Row gutter={[16, 16]}>
        {CAM_GROUPS.map((g) => (
          <Col xs={24} lg={12} key={g.title}>
            <Card size="small" title={g.title} style={{ height: "100%" }}>
              {g.title === "精度" && c.acc_over && (
                <Alert type="error" showIcon style={{ marginBottom: 8 }} message="實測分度精度超過設計值" data-testid="cam-acc-over" />
              )}
              <Descriptions size="small" column={2}>
                {g.keys
                  .filter((k) => fields[k] && !skip(k))
                  .map((k) => (
                    <Descriptions.Item key={k} label={fields[k].label}>
                      {val(k)}
                    </Descriptions.Item>
                  ))}
              </Descriptions>
            </Card>
          </Col>
        ))}
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} lg={12}>
          <Card size="small" title="連結的計算紀錄與圖面">
            <List
              size="small"
              dataSource={c.links}
              locale={{ emptyText: "尚未連結；按「編輯」選計算紀錄或圖面" }}
              renderItem={(l) => (
                <List.Item>
                  <Space>
                    <Tag>{l.kind === "calc" ? l.tool_label : l.role_label}</Tag>
                    <Link href={l.link}>{`${l.number} ${l.title}`}</Link>
                    {l.kind === "calc" && !l.ok && <Tag color="red">NG</Tag>}
                  </Space>
                </List.Item>
              )}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="相似案例" extra={<Link href="/cam-cases?tab=similar">用其他參數找</Link>}>
            {similar?.reason ? (
              <Typography.Text type="secondary">{similar.reason}</Typography.Text>
            ) : (
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={similar?.results ?? []}
                data-testid="cam-similar"
                columns={[
                  { title: "相似度", dataIndex: "similarity", width: 70, render: (v: number) => `${(Math.round(v * 1000) / 10).toFixed(1)}%` },
                  { title: "案例", render: (_, x) => <Link href={`/cam-cases/${x.id}`}>{`${x.number} ${x.title}`}</Link> },
                  { title: "判定", width: 80, render: (_, x) => <Tag color={VERDICT_COLOR[x.verdict]}>{x.verdict_label}</Tag> },
                ]}
              />
            )}
          </Card>
        </Col>
      </Row>

      <CamChecksCard c={c} editor={editor} onSaved={load} />

      <Card
        size="small"
        title={related ? `相關問題（${related.total} 筆，未結案 ${related.open}）` : "相關問題"}
        data-testid="cam-related"
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          連結圖面與機種的品質異常／8D、現場回報、試作問題、設計經驗、ECN，以及同機種機台的 8D 與現場回報。
        </Typography.Paragraph>
        {related && related.total === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有相關問題" />
        ) : (
          <Row gutter={[16, 16]}>
            {related?.groups
              .filter((g) => g.total > 0)
              .map((g) => (
                <Col xs={24} lg={12} key={g.type}>
                  <Card size="small" type="inner" title={`${g.label}（${g.total}${g.open ? `，未結 ${g.open}` : ""}）`}>
                    <List
                      size="small"
                      dataSource={g.items}
                      renderItem={(x) => (
                        <List.Item>
                          <Space>
                            <Link href={x.link}>{`${x.number} ${x.title}`}</Link>
                            <Tag color={x.is_open ? "orange" : undefined}>{x.status_label}</Tag>
                          </Space>
                        </List.Item>
                      )}
                    />
                  </Card>
                </Col>
              ))}
          </Row>
        )}
      </Card>

      <CamCaseModal
        open={modal !== null}
        meta={meta}
        editing={modal === "edit" ? c : null}
        copyFrom={modal === "copy" ? c : null}
        onClose={() => setModal(null)}
        onSaved={(x) => {
          setModal(null);
          if (x.id !== c.id) router.push(`/cam-cases/${x.id}`);
          else load();
        }}
      />
    </Space>
  );
}
