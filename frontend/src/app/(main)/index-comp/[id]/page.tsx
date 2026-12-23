"use client";

import { DownloadOutlined, FileExcelOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Input, Modal, Row, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import CompChart, { biMean, type CompSeries } from "@/components/indexcomp/CompChart";
import { CompFiles } from "@/components/indexcomp/CompWizard";
import { api, authUrl, COMP_STATUS, PRECISION_STATUS, type CompJob, type PrecisionTest } from "@/lib/api";

export default function CompJobPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { message, modal } = App.useApp();
  const [j, setJ] = useState<CompJob | null>(null);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [reason, setReason] = useState("");
  const load = useCallback(() => {
    api<CompJob>(`/api/index-comp/${id}`).then(setJ).catch((e) => message.error(e.message));
  }, [id, message]);
  useEffect(load, [load]);

  async function act(path: string, json?: unknown) {
    try {
      setJ(await api<CompJob>(`/api/index-comp/${id}${path}`, { method: "POST", json }));
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  }
  if (!j) return <Card loading />;
  const r = j.result;
  const series: CompSeries[] = [
    { label: "補償前", targets: r.targets, values: biMean(r.before) },
    { label: "預估", targets: r.targets, values: biMean(r.predicted) },
  ];
  const aft = j.after?.result;
  if (aft) series.push({ label: "補償後再驗", targets: aft.targets ?? r.targets, values: biMean(aft) });
  const c = j.table.controllers[j.controller];
  const unit = j.controller === "fanuc" || j.controller === "mitsubishi" ? "檢出單位" : "°";
  return (
    <div data-testid="cj-detail">
      <Card
        title={
          <Space>
            <span>分度補償 {j.number}</span>
            <Tag color={COMP_STATUS[j.status].color} data-testid="cj-status">
              {j.status_label}
            </Tag>
          </Space>
        }
        extra={
          <Space wrap>
            <Button icon={<DownloadOutlined />} href={authUrl(`/api/index-comp/${j.id}/pdf`)} target="_blank" data-testid="cj-pdf">
              補償報告 PDF
            </Button>
            <Button icon={<FileExcelOutlined />} href={authUrl(`/api/index-comp/${j.id}/export.xlsx`)}>
              Excel
            </Button>
            {j.can_edit && j.status === "draft" && (
              <Button
                type="primary"
                disabled={!j.check.ok}
                data-testid="cj-write"
                onClick={() =>
                  modal.confirm({
                    title: "寫入機台參數",
                    content: `會在機台 ${j.machine.serial} 的控制器參數存一個新版本，更新 ${j.axis} 軸的螺距補償${j.table.backlash ? "與反向間隙補償" : ""}。實際載入控制器前，請依控制器手冊確認軸號、補償點編號、單位與正負號。`,
                    okText: "寫入",
                    okButtonProps: { "data-testid": "cj-write-ok" } as never,
                    onOk: () => act("/write"),
                  })
                }
              >
                寫入機台參數
              </Button>
            )}
            {j.can_edit && j.status === "written" && (!j.verify_test || j.verify_test.status === "cancelled") && (
              <Button
                type="primary"
                data-testid="cj-verify"
                onClick={async () => {
                  try {
                    const t = await api<PrecisionTest>(`/api/index-comp/${j.id}/verify`, { method: "POST" });
                    router.push(`/precision-tests/${t.id}`);
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                }}
              >
                建立再驗單
              </Button>
            )}
            {j.can_edit && j.status === "draft" && (
              <Button danger onClick={() => (setReason(""), setCancelOpen(true))}>
                作廢
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="機台">
            <Link href={`/machines/${j.machine.id}`}>{j.machine.serial}</Link>
          </Descriptions.Item>
          <Descriptions.Item label="來源檢驗單">{j.source_test && <Link href={`/precision-tests/${j.source_test.id}`}>{j.source_test.number}</Link>}</Descriptions.Item>
          <Descriptions.Item label="控制器／軸">{`${j.controller_label}／${j.axis}`}</Descriptions.Item>
          <Descriptions.Item label="補償間隔">{j.settings.interval}°（參考點 {j.settings.ref_angle}°）</Descriptions.Item>
          <Descriptions.Item label="檢出單位">{j.settings.unit_deg}°</Descriptions.Item>
          <Descriptions.Item label="疊加現有補償">{j.table.stacked ? "是" : "否"}</Descriptions.Item>
          {j.param_set_version && (
            <Descriptions.Item label="寫入參數">
              <Link href={`/machines/${j.machine.id}?params=${j.param_set_version}`} data-testid="cj-param-link">
                第 {j.param_set_version} 版
              </Link>
              （{j.written_by} {j.written_at && dayjs(j.written_at).format("YYYY-MM-DD HH:mm")}）
            </Descriptions.Item>
          )}
          {j.verify_test && (
            <Descriptions.Item label="再驗單">
              <Link href={`/precision-tests/${j.verify_test.id}`}>{j.verify_test.number}</Link>
              <Tag style={{ marginLeft: 6 }} color={PRECISION_STATUS[j.verify_test.status].color}>
                {PRECISION_STATUS[j.verify_test.status].label}
              </Tag>
            </Descriptions.Item>
          )}
          {j.note && <Descriptions.Item label="說明">{j.note}</Descriptions.Item>}
          {j.cancel_reason && <Descriptions.Item label="作廢原因">{j.cancel_reason}</Descriptions.Item>}
        </Descriptions>
        {r.warnings.map((w) => (
          <Alert key={w} type="warning" showIcon message={w} style={{ marginTop: 6 }} />
        ))}
      </Card>
      <Card title="精度對照" size="small" style={{ marginTop: 12 }}>
        <Row gutter={16}>
          <Col xs={24} lg={15}>
            <CompChart title="雙向平均偏差：補償前、預估與再驗" series={series} />
          </Col>
          <Col xs={24} lg={9}>
            <Table
              size="small"
              pagination={false}
              rowKey="name"
              data-testid="cj-compare"
              dataSource={[
                { name: "補償前", ...r.before },
                { name: "預估", ...r.predicted },
                ...(aft ? [{ name: "補償後再驗", ...aft }] : []),
              ]}
              columns={[
                { title: "", dataIndex: "name" },
                ...(["a", "r", "b", "e"] as const).map((k) => ({
                  title: `${k.toUpperCase()}（″）`,
                  dataIndex: k,
                  render: (v: number) => <span style={{ color: k !== "e" && j.source.spec[k] !== null && v > (j.source.spec[k] ?? Infinity) ? "#cf1322" : undefined }}>{v}</span>,
                })),
              ]}
            />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              容許值：A {j.source.spec.a ?? "—"}、R {j.source.spec.r ?? "—"}、B {j.source.spec.b ?? "—"}″
              {!aft && j.status === "written" && "；建立再驗單並完成後會顯示補償後結果"}
            </Typography.Text>
          </Col>
        </Row>
      </Card>
      <Card title={`補償表（${j.controller_label}）`} size="small" style={{ marginTop: 12 }}>
        <Table
          size="small"
          rowKey="pos"
          pagination={false}
          scroll={{ y: 260 }}
          dataSource={j.table.points.map((p, i) => ({ ...p, idx: i, value: c.values[i] }))}
          columns={[
            { title: "補償點", dataIndex: "idx" },
            { title: "角度", dataIndex: "pos", render: (v: number) => `${v}°` },
            { title: "本次修正（″）", dataIndex: "correction" },
            { title: "現有補償（″）", dataIndex: "existing" },
            { title: "合計（″）", dataIndex: "total" },
            { title: `數值（${unit}${j.controller === "fanuc" ? "，增量" : ""}）`, dataIndex: "value" },
          ]}
        />
        <Typography.Paragraph style={{ marginTop: 8 }}>
          {j.table.backlash && `反向間隙補償：${j.table.backlash.total}″（${c.backlash} ${unit}）`}
          {j.controller === "fanuc" && `；FANUC 倍率 3623＝${c.mag}`}
        </Typography.Paragraph>
      </Card>
      <Card title="控制器檔案" size="small" style={{ marginTop: 12 }}>
        <Space wrap style={{ marginBottom: 8 }}>
          {j.files.map((f) => (
            <Button key={f.name} size="small" icon={<DownloadOutlined />} href={authUrl(`/api/index-comp/${j.id}/file?name=${encodeURIComponent(f.name)}`)} data-testid="cj-file">
              {f.name}
            </Button>
          ))}
        </Space>
        <CompFiles files={j.files} check={j.check} />
      </Card>
      <Modal title="作廢補償工作" open={cancelOpen} onCancel={() => setCancelOpen(false)} onOk={async () => (await act("/cancel", { reason })) && setCancelOpen(false)}>
        <Input placeholder="作廢原因" value={reason} onChange={(e) => setReason(e.target.value)} />
      </Modal>
    </div>
  );
}
