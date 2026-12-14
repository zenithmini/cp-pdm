"use client";

import { ExpandOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Select, Space, Typography } from "antd";
import { useEffect, useState } from "react";
import FamilyParamsInput, { compactParams } from "@/components/FamilyParamsInput";
import { api, fmtDims, type Item, type ItemFamily, type ParamsSuggest } from "@/lib/api";

type Params = Record<string, string | number | null | undefined>;

/** 設定料號的零件族與參數；有 3D 時可從外框尺寸帶入。 */
export default function ItemParamsModal({
  item,
  onClose,
  onSaved,
}: {
  item: Item | null;
  onClose: () => void;
  onSaved: (i: Item) => void;
}) {
  const { message } = App.useApp();
  const [fams, setFams] = useState<ItemFamily[]>([]);
  const [familyId, setFamilyId] = useState<number | null>(null);
  const [params, setParams] = useState<Params>({});
  const [sug, setSug] = useState<ParamsSuggest | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!item) return;
    setFamilyId(item.family?.id ?? null);
    setParams({ ...item.params });
    setSug(null);
    api<ItemFamily[]>("/api/item-families?active_only=true")
      .then((f) => setFams(item.family && !f.some((x) => x.id === item.family!.id) ? [...f, { ...item.family, fields: [] } as unknown as ItemFamily] : f))
      .catch(() => setFams([]));
    api<ParamsSuggest>(`/api/items/${item.id}/params/suggest`)
      .then(setSug)
      .catch(() => setSug(null));
  }, [item]);

  const fam = fams.find((f) => f.id === familyId);

  function changeFamily(id: number | null) {
    setFamilyId(id);
    setParams(id && id === item?.family?.id ? { ...item.params } : {});
  }

  function fromModel() {
    if (!sug?.dims || !fam) return;
    const next: Params = { ...params };
    let n = 0;
    for (const f of fam.fields) {
      if (f.type === "number" && f.bbox !== null && f.bbox < sug.dims.length) {
        next[f.key] = Math.round(sug.dims[f.bbox] * 10) / 10;
        n += 1;
      }
    }
    setParams(next);
    message.info(n ? `已從 3D 外框帶入 ${n} 個參數，請確認` : "這個零件族沒有設定外框對應的參數");
  }

  async function save() {
    if (!item) return;
    setSaving(true);
    try {
      const r = await api<Item>(`/api/items/${item.id}/params`, {
        method: "PUT",
        json: { family_id: familyId, params: familyId ? compactParams(params) : {} },
      });
      message.success("已儲存零件族與參數");
      onSaved(r);
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={item ? `零件族與參數：${item.number} ${item.name}` : ""}
      open={!!item}
      onCancel={onClose}
      onOk={save}
      confirmLoading={saving}
      okText="儲存"
      width={640}
      destroyOnClose
      okButtonProps={{ "data-testid": "item-params-ok" } as never}
    >
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        {sug?.family && sug.family.id !== familyId && (
          <Alert
            type="info"
            showIcon
            message={
              <Space wrap>
                依品名建議零件族「{sug.family.name}」
                <a onClick={() => changeFamily(sug.family!.id)} data-testid="item-params-use-suggest">
                  套用
                </a>
              </Space>
            }
          />
        )}
        <Space>
          零件族
          <Select
            allowClear
            placeholder="選擇零件族"
            style={{ width: 220 }}
            value={familyId ?? undefined}
            onChange={(v) => changeFamily(v ?? null)}
            options={fams.map((f) => ({ value: f.id, label: `${f.name}（${f.code}）` }))}
            data-testid="item-params-family"
          />
          {fam && sug?.dims && (
            <Button icon={<ExpandOutlined />} onClick={fromModel} data-testid="item-params-from3d">
              從 3D 帶入
            </Button>
          )}
        </Space>
        {sug && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {sug.dims ? `3D 外框尺寸（由大到小）：${fmtDims(sug.dims)} mm` : sug.hint}
          </Typography.Text>
        )}
        {fam ? (
          fam.fields.length ? (
            <FamilyParamsInput fields={fam.fields} value={params} onChange={setParams} testid="item-param" />
          ) : (
            <Typography.Text type="secondary">這個零件族沒有參數範本</Typography.Text>
          )
        ) : (
          <Typography.Text type="secondary">不選零件族時會清除參數</Typography.Text>
        )}
        {item && Object.keys(item.params_orphans ?? {}).length > 0 && (
          <Alert
            type="warning"
            showIcon
            message={`範本已移除的參數：${Object.entries(item.params_orphans)
              .map(([k, v]) => `${k}=${v}`)
              .join("；")}（儲存時保留）`}
          />
        )}
      </Space>
    </Modal>
  );
}
