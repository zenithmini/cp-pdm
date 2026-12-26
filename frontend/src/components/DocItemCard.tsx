"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Popconfirm, Space, Tag } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ErpStatusTag from "@/components/ErpStatusTag";
import ItemFormModal from "@/components/ItemFormModal";
import ItemParamsModal from "@/components/ItemParamsModal";
import { api, ITEM_STATUS, type DocItem, type Item } from "@/lib/api";
import { gated } from "@/lib/session";

/** 文件頁的料號卡片（只有版次綁在編號上的圖面或 3D 才顯示）。refresh 改變時重新讀取（例如發行後）。 */
function DocItemCard({ docId, editable, refresh }: { docId: number; editable: boolean; refresh: string }) {
  const { message } = App.useApp();
  const [data, setData] = useState<DocItem | null>(null);
  const [open, setOpen] = useState(false);
  const [paramsOpen, setParamsOpen] = useState(false);

  const load = useCallback(() => {
    api<DocItem>(`/api/documents/${docId}/item`)
      .then(setData)
      .catch(() => setData(null));
  }, [docId]);
  useEffect(load, [load, refresh]);

  if (!data?.applicable) return null;
  const item = data.item;

  async function toggle(i: Item) {
    try {
      await api(`/api/items/${i.id}/${i.status === "inactive" ? "activate" : "inactivate"}`, { method: "POST" });
      message.success(i.status === "inactive" ? "已重新啟用" : "已停用");
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Card
      size="small"
      title={
        <Space>
          料號
          {item && <Link href={`/items?q=${encodeURIComponent(item.number)}`}>{item.number}</Link>}
          {item && <Tag color={ITEM_STATUS[item.status].color}>{ITEM_STATUS[item.status].label}</Tag>}
          {item && item.status !== "draft" && <ErpStatusTag erp={item.erp} />}
        </Space>
      }
      extra={
        editable &&
        (item ? (
          <Space>
            <Button size="small" onClick={() => setOpen(true)}>
              編輯料號
            </Button>
            <Button size="small" onClick={() => setParamsOpen(true)} data-testid="item-params-edit">
              零件族與參數
            </Button>
            <Popconfirm
              title={item.status === "inactive" ? "重新啟用這個料號？" : "停用這個料號？"}
              description={item.status === "inactive" ? "圖面有發行版時會再送一次給 ERP。" : "會通知 ERP 停用；之後發行也不會自動重新啟用。"}
              onConfirm={() => toggle(item)}
            >
              <Button size="small">{item.status === "inactive" ? "重新啟用" : "停用"}</Button>
            </Popconfirm>
          </Space>
        ) : (
          !data.part_conflict && (
            <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
              建立料號
            </Button>
          )
        ))
      }
      data-testid="doc-item-card"
    >
      {item ? (
        <>
          <Descriptions size="small" column={{ xs: 1, md: 3 }}>
            <Descriptions.Item label="品名">{item.name}</Descriptions.Item>
            <Descriptions.Item label="規格">{item.spec || "—"}</Descriptions.Item>
            <Descriptions.Item label="材質">{item.material || "—"}</Descriptions.Item>
            <Descriptions.Item label="單位">{item.unit}</Descriptions.Item>
            <Descriptions.Item label="類別">{item.category || "—"}</Descriptions.Item>
            <Descriptions.Item label="重量">{item.weight != null ? `${item.weight} kg` : "—"}</Descriptions.Item>
            {(item.heat_treatment || item.surface_treatment) && (
              <Descriptions.Item label="熱處理／表面處理">{[item.heat_treatment, item.surface_treatment].filter(Boolean).join("、")}</Descriptions.Item>
            )}
            {item.unit_cost != null && <Descriptions.Item label="自製件單價（估）">{item.unit_cost.toLocaleString()} 元</Descriptions.Item>}
            <Descriptions.Item label="發行版次">{item.released_revision || "—"}</Descriptions.Item>
            <Descriptions.Item label="零件族與參數" span={3}>
              <span data-testid="item-params">
                {item.family ? (
                  <Space size={4} wrap>
                    <Link href={`/part-search?family=${item.family.id}`}>{item.family.name}</Link>
                    <span>{item.params_label || "（未填參數）"}</span>
                    {item.params_missing.length > 0 && <Tag color="orange">缺 {item.params_missing.join("、")}</Tag>}
                  </Space>
                ) : (
                  "—"
                )}
              </span>
            </Descriptions.Item>
          </Descriptions>
          {item.status === "draft" && (
            <Alert type="info" showIcon message="草稿：圖面或 3D 第一次發行時自動啟用並送給 ERP。" style={{ marginTop: 8 }} />
          )}
          {item.status === "inactive" && <Alert type="warning" showIcon message="料號已停用：發行新版次不會通知 ERP。" style={{ marginTop: 8 }} />}
        </>
      ) : data.part_conflict ? (
        <Alert type="warning" showIcon message={`這個圖號已經是外購件料號，不能再建立自製件料號。`} />
      ) : (
        <Alert type="info" showIcon message="還沒有料號。第一次發行時會自動建立，也可以先建立並填好規格、材質。" />
      )}
      <ItemParamsModal item={paramsOpen ? item : null} onClose={() => setParamsOpen(false)} onSaved={() => load()} />
      <ItemFormModal
        open={open}
        item={item}
        initial={data.suggest}
        onClose={() => setOpen(false)}
        onSaved={() => load()}
      />
    </Card>
  );
}

export default gated("parts", DocItemCard);
