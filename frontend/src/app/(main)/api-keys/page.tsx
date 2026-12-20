"use client";

import { CopyOutlined, PlusOutlined, StopOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Form, Input, Modal, Popconfirm, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { API_KEY_SCOPES, api, type ApiKey } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const fmt = (t: string | null) => (t ? dayjs(t).format("YYYY-MM-DD HH:mm") : "—");

/** API 金鑰：給 ERP 查詢已發行 BOM、給 CAD Worker 回寫 BOM。 */
export default function ApiKeysPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [keys, setKeys] = useState<ApiKey[]>([]);
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<ApiKey | null>(null);
  const [form] = Form.useForm();

  const load = useCallback(() => api<ApiKey[]>("/api/api-keys").then(setKeys), []);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以管理 API 金鑰" />;

  async function create() {
    const v = await form.validateFields();
    try {
      const k = await api<ApiKey>("/api/api-keys", { method: "POST", json: { name: v.name, scopes: v.scopes } });
      setCreating(false);
      form.resetFields();
      setCreated(k);
      await load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const origin = typeof window === "undefined" ? "" : window.location.origin;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title="API 金鑰（ERP／CAD Worker）"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
            建立金鑰
          </Button>
        }
      >
        <Table<ApiKey>
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={keys}
          columns={[
            { title: "名稱", dataIndex: "name" },
            { title: "金鑰開頭", dataIndex: "prefix", render: (p) => <code>pdm_{p}_…</code> },
            {
              title: "用途",
              dataIndex: "scopes",
              width: 180,
              render: (scopes: ApiKey["scopes"]) =>
                (scopes ?? []).map((s) => (
                  <Tag key={s} color={s === "cad_worker" ? "geekblue" : "gold"}>
                    {API_KEY_SCOPES[s] ?? s}
                  </Tag>
                )),
            },
            {
              title: "狀態",
              dataIndex: "is_active",
              width: 90,
              render: (a) => (a ? <Tag color="green">使用中</Tag> : <Tag>已停用</Tag>),
            },
            { title: "建立者", dataIndex: "created_by", width: 120 },
            { title: "建立時間", dataIndex: "created_at", width: 150, render: fmt },
            { title: "最後使用", dataIndex: "last_used_at", width: 150, render: fmt },
            {
              title: "",
              width: 90,
              render: (_, k) =>
                k.is_active && (
                  <Popconfirm
                    title={`停用「${k.name}」？`}
                    description="使用這把金鑰的系統會立即無法存取"
                    onConfirm={async () => {
                      await api(`/api/api-keys/${k.id}`, { method: "DELETE" });
                      message.success("已停用");
                      await load();
                    }}
                  >
                    <Button size="small" danger icon={<StopOutlined />}>
                      停用
                    </Button>
                  </Popconfirm>
                ),
            },
          ]}
        />
      </Card>

      <Card title="使用說明">
        <Typography.Paragraph>
          ERP 預設用「BOM 匯出 Excel」交換資料（文件的 BOM 分頁）。需要系統直接串接時，用 API 金鑰呼叫以下唯讀介面，Header 帶{" "}
          <code>X-API-Key: 金鑰</code>：
        </Typography.Paragraph>
        <ul>
          <li>
            <code>GET {origin}/api/erp/bom/RSH320AA0000?levels=1</code>：查<strong>已發行</strong>的 BOM。完整圖號指定版次；只給圖號主體（RSH320AA00）取最新發行版；
            levels=0 展開到底。
          </li>
          <li>
            <code>GET {origin}/api/erp/items/料號</code>：料號基本資料（圖號的最新發行版次，或外購件的廠牌、型號、供應商）。
          </li>
        </ul>
        <Typography.Paragraph>
          「CAD Worker」用途的金鑰給 Windows 轉檔主機使用（安裝方式見 cad-worker/install.md），狀態在{" "}
          <Link href="/cad-worker">CAD Worker</Link> 頁查看。兩種用途的金鑰互相不能使用對方的介面。
        </Typography.Paragraph>
        <Typography.Paragraph type="secondary">
          另外可以設定環境變數 PDM_WEBHOOK_URL，有 BOM 的文件發行時系統會主動通知 ERP（附 HMAC-SHA256 簽章）。
        </Typography.Paragraph>
      </Card>

      <Modal title="建立 API 金鑰" open={creating} onOk={create} onCancel={() => setCreating(false)} okText="建立" destroyOnHidden>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="用途名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
            <Input placeholder="例如：鼎新 ERP、CAD Worker" maxLength={100} />
          </Form.Item>
          <Form.Item name="scopes" label="用途" initialValue={["erp"]} rules={[{ required: true, message: "至少選一種用途" }]}>
            <Checkbox.Group
              options={[
                { label: "ERP 查詢（已發行 BOM、料號）", value: "erp" },
                { label: "CAD Worker（領轉檔工作、回寫 BOM 與屬性）", value: "cad_worker" },
              ]}
            />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="金鑰已建立"
        open={!!created}
        onCancel={() => setCreated(null)}
        footer={
          <Button type="primary" onClick={() => setCreated(null)}>
            我已複製
          </Button>
        }
      >
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="完整金鑰只會顯示這一次，請立即複製並妥善保管。" />
        <Space.Compact style={{ width: "100%" }}>
          <Input readOnly value={created?.key} data-testid="new-api-key" />
          <Button
            icon={<CopyOutlined />}
            onClick={() => {
              navigator.clipboard?.writeText(created?.key ?? "");
              message.success("已複製");
            }}
          >
            複製
          </Button>
        </Space.Compact>
      </Modal>
    </Space>
  );
}
