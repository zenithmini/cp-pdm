"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { fmtNum } from "@/components/MechCalcResult";
import PartFormModal from "@/components/PartFormModal";
import PreferenceTag from "@/components/PreferenceTag";
import { api, STD_STATUS, type CalcParts, type CalcPartCandidate, type Part, type PartClass, type Vendor } from "@/lib/api";

const OP = { ">=": "≥", "=": "=", "~": "約" } as const;

/** P58：計算紀錄依結果找現有外購件（優選排前、限用與停產排後），沒有時預填規格申請新外購件。 */
export default function CalcRunParts({ runId, editable, onChanged }: { runId: number; editable: boolean; onChanged: () => void }) {
  const { message } = App.useApp();
  const [data, setData] = useState<CalcParts | null>(null);
  const [creating, setCreating] = useState(false);
  const [classes, setClasses] = useState<PartClass[]>([]);
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const load = useCallback(() => {
    api<CalcParts>(`/api/mech-calc/runs/${runId}/parts`)
      .then(setData)
      .catch(() => setData(null));
  }, [runId]);
  useEffect(load, [load]);

  if (!data || !data.supported) return null;

  const use = async (p: CalcPartCandidate) => {
    try {
      await api(`/api/mech-calc/runs/${runId}/parts/${p.id}/use`, { method: "POST" });
      message.success(`已採用 ${p.part_number}`);
      load();
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const openCreate = async () => {
    const [c, v] = await Promise.all([api<PartClass[]>("/api/part-classes"), api<Vendor[]>("/api/vendors")]);
    setClasses(c);
    setVendors(v);
    setCreating(true);
  };

  return (
    <Card
      size="small"
      title="對應料號"
      data-testid="calc-parts"
      extra={
        editable && (
          <Button size="small" icon={<PlusOutlined />} onClick={openCreate} data-testid="calc-parts-new">
            申請新外購件
          </Button>
        )
      }
    >
      <Space wrap size={4} style={{ marginBottom: 8 }} data-testid="calc-parts-criteria">
        <Typography.Text type="secondary">找料條件：</Typography.Text>
        {data.criteria.length ? (
          data.criteria.map((c) => (
            <Tag key={c.key}>
              {c.label} {OP[c.op]} {typeof c.value === "number" ? fmtNum(c.value) : c.value}
              {c.unit && ` ${c.unit}`}
            </Tag>
          ))
        ) : (
          <Typography.Text type="secondary">計算結果不足以判斷規格</Typography.Text>
        )}
      </Space>
      {data.items.length ? (
        <Table<CalcPartCandidate>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={data.items}
          columns={[
            {
              title: "料號",
              width: 140,
              render: (_, p) => (
                <Link href={`/parts/${p.id}`} data-testid={`calc-part-${p.part_number}`}>
                  {p.part_number}
                </Link>
              ),
            },
            {
              title: "品名",
              render: (_, p) => (
                <Space size={4} wrap>
                  {p.name}
                  <PreferenceTag mark={p} showNote={false} />
                  {p.std_status === "nonstandard" && <Tag color={STD_STATUS.nonstandard.color}>非標準</Tag>}
                  {p.warnings.map((w) => (
                    <Typography.Text key={w} type="danger" style={{ fontSize: 12 }}>
                      {w}
                    </Typography.Text>
                  ))}
                </Space>
              ),
            },
            { title: "廠牌／型號", width: 180, render: (_, p) => [p.manufacturer, p.model_no].filter(Boolean).join(" ") || "—" },
            { title: "裕度", width: 80, align: "right", render: (_, p) => (p.margin != null ? `${fmtNum(p.margin)} 倍` : "—") },
            {
              title: "",
              width: 90,
              render: (_, p) =>
                p.selected ? (
                  <Tag color="blue">已採用</Tag>
                ) : (
                  editable && (
                    <Button size="small" onClick={() => use(p)} data-testid={`calc-use-${p.part_number}`}>
                      採用
                    </Button>
                  )
                ),
            },
          ]}
        />
      ) : (
        <Alert
          type="info"
          showIcon
          data-testid="calc-parts-none"
          message="沒有符合條件的現有外購件"
          description={
            data.prefill?.class_name
              ? `可以按「申請新外購件」，會預填分類「${data.prefill.class_name}」與規格${data.prefill.name ? `（${data.prefill.name}）` : ""}。`
              : "可以按「申請新外購件」建立；先在外購件分類載入內建標準件範本可自動預填規格。"
          }
        />
      )}
      <PartFormModal
        open={creating}
        classes={classes}
        vendors={vendors}
        prefill={data.prefill}
        onClose={() => setCreating(false)}
        onSaved={(p: Part) => {
          setCreating(false);
          message.success(`已建立 ${p.part_number}`);
          load();
        }}
      />
    </Card>
  );
}
