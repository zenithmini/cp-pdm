"use client";

import { StarFilled, StopOutlined } from "@ant-design/icons";
import { App, Form, Input, Modal, Segmented, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type Preference } from "@/lib/api";

export interface PreferenceTarget {
  id: number;
  number: string;
  name: string;
  preference?: Preference;
  preference_note?: string;
  alt_number?: string;
}

/** 管理員把料號標成優選（公司標準、常用件）或限用（新設計不要用，可指定建議改用的料號）。 */
export default function PreferenceModal({
  kind,
  target,
  onClose,
  onSaved,
}: {
  kind: "item" | "part";
  target: PreferenceTarget | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<{ preference: Preference; note: string; alt_number: string }>();
  const [saving, setSaving] = useState(false);
  const pref = Form.useWatch("preference", form);

  useEffect(() => {
    if (target)
      form.setFieldsValue({ preference: target.preference ?? "normal", note: target.preference_note ?? "", alt_number: target.alt_number ?? "" });
  }, [target, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      await api(`/api/${kind === "item" ? "items" : "parts"}/${target!.id}/preference`, {
        method: "PUT",
        json: { preference: v.preference, note: v.note ?? "", alt_number: v.preference === "restricted" ? (v.alt_number ?? "") : "" },
      });
      message.success("已更新標記");
      onClose();
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={target ? `標記：${target.number} ${target.name}` : ""}
      open={!!target}
      onCancel={onClose}
      onOk={save}
      okText="儲存"
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "pref-save" } as never}
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item name="preference" label="標記">
          <Segmented
            data-testid="pref-choice"
            options={[
              { value: "normal", label: "一般" },
              { value: "preferred", label: "優選", icon: <StarFilled style={{ color: "#52c41a" }} /> },
              { value: "restricted", label: "限用", icon: <StopOutlined style={{ color: "#ff4d4f" }} /> },
            ]}
          />
        </Form.Item>
        <Typography.Paragraph type="secondary" style={{ marginTop: -12 }}>
          {pref === "preferred"
            ? "優選：公司標準件或建議優先使用的料號，推薦與 BOM 搜尋時排在前面。"
            : pref === "restricted"
              ? "限用：新設計不要再用（例如停產、已合併）。BOM 加料時會提醒並建議改用的料號；用到它的設計中組立會收到通知。"
              : "一般料號，不特別標示。"}
        </Typography.Paragraph>
        <Form.Item
          name="note"
          label="原因"
          rules={[{ required: pref === "restricted", whitespace: true, message: "限用要寫原因" }]}
        >
          <Input.TextArea rows={2} maxLength={500} placeholder={pref === "restricted" ? "例如 已停產、鑄件模具報廢" : "例如 公司標準軸承座"} data-testid="pref-note" />
        </Form.Item>
        {pref === "restricted" && (
          <Form.Item name="alt_number" label="建議改用的料號" extra="自製件或外購件料號，可以空白">
            <Input maxLength={40} placeholder="例如 RSH320AF00 或 BRG-6204ZZ" data-testid="pref-alt" />
          </Form.Item>
        )}
      </Form>
    </Modal>
  );
}
