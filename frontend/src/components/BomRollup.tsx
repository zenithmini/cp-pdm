"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, Collapse, Empty, Row, Space, Spin, Statistic, Table, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { SERIES_COLORS } from "@/components/BarChart";
import { api, authUrl, ROLLUP_SOURCES, type BomRollup as Rollup, type RollupMissing, type RollupNode } from "@/lib/api";

type Row = Omit<RollupNode, "children"> & { key: string; children?: Row[] };

function toRows(nodes: RollupNode[], prefix = ""): Row[] {
  return nodes.map((n, i) => {
    const key = `${prefix}${i}`;
    return { ...n, key, children: n.children.length ? toRows(n.children, `${key}.`) : undefined };
  });
}

const kg = (v: number | null | undefined) => (v == null ? "—" : `${v.toLocaleString(undefined, { maximumFractionDigits: 3 })}`);
const money = (v: number | null | undefined) => (v == null ? "—" : v.toLocaleString(undefined, { maximumFractionDigits: 0 }));

/** 數值旁的來源標記：估算、子件不完整、缺資料。 */
function Flag({ value, source, partial, note }: { value: number | null; source: string | null; partial: boolean; note?: string }) {
  if (value == null)
    return (
      <Tooltip title={note || "缺資料"}>
        <Tag color="red" style={{ marginInlineEnd: 0 }}>
          缺
        </Tag>
      </Tooltip>
    );
  if (partial)
    return (
      <Tooltip title="部分子件缺資料，只加總有資料的">
        <Tag color="gold" style={{ marginInlineEnd: 0 }}>
          不完整
        </Tag>
      </Tooltip>
    );
  if (source === "estimate")
    return (
      <Tooltip title={`依重量 × 材料與處理每公斤單價估算${note ? `；${note}` : ""}`}>
        <Tag style={{ marginInlineEnd: 0 }}>估</Tag>
      </Tooltip>
    );
  return null;
}

/** 材料重量分佈：單一數列的橫條，數值直接標在條旁。 */
function MaterialBars({ rows }: { rows: Rollup["materials"] }) {
  if (!rows.length) return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="自製件都還沒有重量" />;
  const max = Math.max(...rows.map((r) => r.weight), 0.001);
  return (
    <div style={{ display: "grid", gridTemplateColumns: "88px 1fr 128px", rowGap: 10, columnGap: 10, alignItems: "center" }} data-testid="rollup-materials">
      {rows.map((r) => (
        <div key={r.material || "-"} style={{ display: "contents" }}>
          <Typography.Text style={{ fontSize: 13 }} ellipsis>
            {r.material || "未指定"}
          </Typography.Text>
          <Tooltip title={`${r.material || "未指定材質"}：${kg(r.weight)} kg，${r.count} 項`}>
            <div style={{ height: 16, padding: "4px 0", cursor: "default" }}>
              <div
                style={{
                  height: 8,
                  width: `${Math.max((r.weight / max) * 100, 1)}%`,
                  background: r.material ? SERIES_COLORS[0] : "#c8c8c8",
                  borderRadius: "0 4px 4px 0",
                }}
              />
            </div>
          </Tooltip>
          <Typography.Text style={{ fontSize: 13, whiteSpace: "nowrap" }}>
            {kg(r.weight)} kg <Typography.Text type="secondary">（{Math.round(r.share * 100)}%）</Typography.Text>
          </Typography.Text>
        </div>
      ))}
    </div>
  );
}

function MissingTable({ rows }: { rows: RollupMissing[] }) {
  return (
    <Table<RollupMissing>
      size="small"
      rowKey={(r) => `${r.path}-${r.reason}`}
      pagination={false}
      dataSource={rows}
      columns={[
        { title: "項次", dataIndex: "path", width: 90 },
        { title: "圖號／料號", dataIndex: "number", width: 170 },
        { title: "名稱", dataIndex: "name" },
        { title: "合計數量", dataIndex: "total_quantity", width: 90 },
        { title: "原因", dataIndex: "reason", width: 260 },
      ]}
    />
  );
}

/** BOM「重量與成本」：多階加總、材料分佈、缺資料清單與匯出。 */
export default function BomRollup({ docId, versionId }: { docId: number; versionId?: number }) {
  const [data, setData] = useState<Rollup | null>(null);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState<React.Key[]>([]);
  const q = versionId ? `?version_id=${versionId}` : "";

  useEffect(() => {
    setData(null);
    api<Rollup>(`/api/documents/${docId}/bom/rollup${q}`)
      .then((d) => {
        setData(d);
        const keys: string[] = [];
        const walk = (rs: Row[]) => rs.forEach((r) => r.children && (keys.push(r.key), walk(r.children)));
        walk(toRows(d.lines));
        setExpanded(keys);
      })
      .catch((e) => setError(e.message));
  }, [docId, q]);

  const rows = useMemo(() => (data ? toRows(data.lines) : []), [data]);
  if (error) return <Alert type="error" message={error} />;
  if (!data) return <Spin />;

  const diff = data.measured_weight && data.total_weight ? (data.total_weight - data.measured_weight) / data.measured_weight : null;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }} data-testid="bom-rollup">
      <Row gutter={16}>
        <Col span={6}>
          <Card size="small">
            <Statistic title="總重" value={data.total_weight} precision={2} suffix="kg" />
            {!data.weight_complete && <Tag color="gold">缺 {data.missing_weight.length} 項重量，未計入</Tag>}
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="估計成本" value={data.total_cost} precision={0} suffix="元" />
            {!data.cost_complete && <Tag color="gold">缺 {data.missing_cost.length} 項成本，未計入</Tag>}
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="自製件" value={data.categories.make.weight} precision={2} suffix="kg" />
            <Typography.Text type="secondary">
              {data.categories.make.count} 項・{money(data.categories.make.cost)} 元
            </Typography.Text>
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small">
            <Statistic title="外購件" value={data.categories.buy.weight} precision={2} suffix="kg" />
            <Typography.Text type="secondary">
              {data.categories.buy.count} 項・{money(data.categories.buy.cost)} 元
            </Typography.Text>
          </Card>
        </Col>
      </Row>

      <Typography.Text type="secondary">
        這裡只算材料與處理費。要含加工途程、組裝工時、匯率換算與管銷利潤，請{" "}
        <Link href={`/estimates?new=${docId}`} data-testid="rollup-estimate">
          建立成本估算單
        </Link>
        。
      </Typography.Text>
      {diff !== null && Math.abs(diff) > 0.05 && (
        <Alert
          type="info"
          showIcon
          message={`組立料號登錄的重量 ${kg(data.measured_weight)} kg，與 BOM 加總 ${kg(data.total_weight)} kg 相差 ${Math.round(diff * 100)}%`}
          description="可能有子件缺重量、BOM 漏列零件，或 CAD 量測值已過時。"
        />
      )}
      {data.foreign.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message={`外幣單價未換算：${data.foreign.map((f) => `${f.currency} ${f.amount.toLocaleString()}`).join("、")}（不計入估計成本）`}
        />
      )}

      <Space style={{ justifyContent: "space-between", width: "100%" }}>
        <Typography.Text type="secondary">
          成本是估算：自製件用手填單價，沒填時依 重量 ×（材料＋熱處理＋表面處理每公斤單價）；不含加工工時。
          <Link href="/materials">材料與處理單價</Link>
        </Typography.Text>
        <Button icon={<DownloadOutlined />} href={authUrl(`/api/documents/${docId}/bom/rollup.xlsx${q}`)} data-testid="rollup-export">
          匯出 Excel
        </Button>
      </Space>

      <Table<Row>
        rowKey="key"
        size="small"
        pagination={false}
        dataSource={rows}
        scroll={{ x: 1000 }}
        expandable={{ expandedRowKeys: expanded, onExpandedRowsChange: (k) => setExpanded([...k]) }}
        columns={[
          { title: "項次", width: 100, render: (_, r) => r.path },
          {
            title: "圖號／料號",
            width: 170,
            render: (_, r) =>
              r.document ? (
                <Link href={`/documents/${r.document.id}`}>{r.number}</Link>
              ) : r.part ? (
                <Link href={`/parts/${r.part.id}`}>{r.number}</Link>
              ) : (
                <Typography.Text type="danger">{r.number}</Typography.Text>
              ),
          },
          { title: "名稱", dataIndex: "name", ellipsis: true },
          {
            title: "材質／處理",
            width: 150,
            render: (_, r) =>
              r.children ? (
                <Typography.Text type="secondary">組立</Typography.Text>
              ) : r.rollup.category === "buy" ? (
                <Typography.Text type="secondary">外購件</Typography.Text>
              ) : (
                <span style={{ fontSize: 13 }}>
                  {r.rollup.material || "—"}
                  {(r.rollup.heat_treatment || r.rollup.surface_treatment) && (
                    <Typography.Text type="secondary"> {[r.rollup.heat_treatment, r.rollup.surface_treatment].filter(Boolean).join("、")}</Typography.Text>
                  )}
                </span>
              ),
          },
          { title: "合計數量", width: 80, align: "right", render: (_, r) => r.total_quantity },
          {
            title: "單重 kg",
            width: 110,
            align: "right",
            render: (_, r) => (
              <Space size={4}>
                {kg(r.rollup.unit_weight)}
                <Flag value={r.rollup.unit_weight} source={r.rollup.weight_source} partial={r.rollup.weight_partial} />
              </Space>
            ),
          },
          { title: "合計重 kg", width: 100, align: "right", render: (_, r) => kg(r.rollup.total_weight) },
          {
            title: "單價 元",
            width: 120,
            align: "right",
            render: (_, r) => (
              <Space size={4}>
                {money(r.rollup.unit_cost)}
                <Flag value={r.rollup.unit_cost} source={r.rollup.cost_source} partial={r.rollup.cost_partial} note={r.rollup.cost_note} />
              </Space>
            ),
          },
          { title: "合計 元", width: 100, align: "right", render: (_, r) => money(r.rollup.total_cost) },
          {
            title: "來源",
            width: 80,
            render: (_, r) => (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {r.rollup.cost_source ? ROLLUP_SOURCES[r.rollup.cost_source] : ""}
              </Typography.Text>
            ),
          },
        ]}
        summary={() => (
          <Table.Summary.Row>
            <Table.Summary.Cell index={0} colSpan={6}>
              <Typography.Text strong>合計</Typography.Text>
            </Table.Summary.Cell>
            <Table.Summary.Cell index={6} align="right">
              <Typography.Text strong>{kg(data.total_weight)}</Typography.Text>
            </Table.Summary.Cell>
            <Table.Summary.Cell index={7} />
            <Table.Summary.Cell index={8} align="right">
              <Typography.Text strong>{money(data.total_cost)}</Typography.Text>
            </Table.Summary.Cell>
            <Table.Summary.Cell index={9} />
          </Table.Summary.Row>
        )}
      />

      <Card size="small" title="自製件材料重量分佈">
        <MaterialBars rows={data.materials} />
      </Card>

      {(data.missing_weight.length > 0 || data.missing_cost.length > 0) && (
        <Collapse
          data-testid="rollup-missing"
          items={[
            ...(data.missing_weight.length
              ? [{ key: "w", label: `缺重量（${data.missing_weight.length} 項）`, children: <MissingTable rows={data.missing_weight} /> }]
              : []),
            ...(data.missing_cost.length
              ? [{ key: "c", label: `缺成本（${data.missing_cost.length} 項）`, children: <MissingTable rows={data.missing_cost} /> }]
              : []),
          ]}
        />
      )}
    </Space>
  );
}
