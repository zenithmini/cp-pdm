"use client";

import { App, Form, Input, Modal, Segmented, Select, Space, Tag, Typography } from "antd";
import { useEffect, useRef, useState } from "react";
import { api, REQ_TARGET, type ReqTarget, type ReqTargetType, type Requirement } from "@/lib/api";

const TYPES: ReqTargetType[] = ["document", "calc", "stack", "fmea", "inspection"];
const HINT: Record<ReqTargetType, string> = {
  document: "實現這條需求的圖面、3D 或組立；只表示「已實現」，不算驗證",
  calc: "讀取計算書的 OK／NG 判定；可指定其中一個結果，沒指定時看全部結果",
  stack: "讀取公差分析確認後的判定（合格、統計合格、不合格）",
  fmea: "已確認且沒有未結案的 H 項目時算已驗證",
  inspection: "讀取檢驗單完成後的判定（合格、特採、不合格）",
};

/** 新增需求關聯：先選類型，再搜尋目標；計算書可以選結果名稱。 */
export default function RequirementLinkModal({
  req,
  open,
  onClose,
  onSaved,
}: {
  req: Requirement;
  open: boolean;
  onClose: () => void;
  onSaved: (r: Requirement) => void;
}) {
  const { message } = App.useApp();
  const [type, setType] = useState<ReqTargetType>("calc");
  const [items, setItems] = useState<ReqTarget[]>([]);
  const [loading, setLoading] = useState(false);
  const [targetId, setTargetId] = useState<number | null>(null);
  const [result, setResult] = useState<string>("");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  const search = (q: string, t: ReqTargetType = type) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      setLoading(true);
      try {
        const sp = new URLSearchParams({ type: t });
        if (q) sp.set("q", q);
        setItems((await api<{ items: ReqTarget[] }>(`/api/requirements/targets?${sp}`)).items);
      } catch (e) {
        message.error((e as Error).message);
      } finally {
        setLoading(false);
      }
    }, 250);
  };

  useEffect(() => {
    if (!open) return;
    setTargetId(null);
    setResult("");
    setNote("");
    search("", type);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, type]);

  const target = items.find((x) => x.id === targetId);

  async function save() {
    if (!targetId) {
      message.warning("請選擇關聯目標");
      return;
    }
    setSaving(true);
    try {
      const r = await api<Requirement>(`/api/requirements/${req.id}/links`, {
        method: "POST",
        json: { target_type: type, target_id: targetId, result_name: type === "calc" ? result : "", note },
      });
      message.success("已新增關聯");
      onSaved(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={`新增關聯：${req.number} ${req.title}`}
      open={open}
      onCancel={onClose}
      onOk={save}
      okText="新增"
      confirmLoading={saving}
      width={640}
      okButtonProps={{ "data-testid": "req-link-ok" } as never}
    >
      <Space direction="vertical" style={{ width: "100%" }} size={12}>
        <Segmented<ReqTargetType>
          value={type}
          onChange={setType}
          options={TYPES.map((t) => ({ value: t, label: REQ_TARGET[t] }))}
          data-testid="req-link-type"
        />
        <Typography.Text type="secondary">{HINT[type]}</Typography.Text>
        <Form layout="vertical">
          <Form.Item label="目標" required>
            <Select
              showSearch
              value={targetId ?? undefined}
              onChange={(v) => {
                setTargetId(v);
                setResult("");
              }}
              filterOption={false}
              onSearch={(q) => search(q)}
              loading={loading}
              placeholder="輸入編號或名稱搜尋"
              options={items.map((x) => ({
                value: x.id,
                label: (
                  <span>
                    {x.label} {x.title} <Tag style={{ marginLeft: 4 }}>{x.status_label}</Tag>
                  </span>
                ),
              }))}
              data-testid="req-link-target"
            />
          </Form.Item>
          {type === "calc" && target && (
            <Form.Item label="計算結果" extra={target.results?.length ? "不指定時，全部結果都 OK 才算已驗證" : "這份計算書還沒有關鍵結果"}>
              <Select
                allowClear
                value={result || undefined}
                onChange={(v) => setResult(v ?? "")}
                placeholder="全部結果"
                options={(target.results ?? []).map((r) => ({
                  value: r.name,
                  label: `${r.name} = ${r.value ?? "—"} ${r.unit ?? ""} ${r.ok === true ? "OK" : r.ok === false ? "NG" : ""}`,
                }))}
                data-testid="req-link-result"
              />
            </Form.Item>
          )}
          <Form.Item label="備註">
            <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="例如：依 6204ZZ、1500 rpm 計算" />
          </Form.Item>
        </Form>
      </Space>
    </Modal>
  );
}
