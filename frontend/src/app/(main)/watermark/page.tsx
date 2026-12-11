"use client";

import { EyeOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, Form, Input, Row, Slider, Space, Spin, Switch, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import ApprovalStampCard from "@/components/ApprovalStampCard";
import { api, auth, type WatermarkState } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";
import { resetWatermark } from "@/lib/watermark";

interface WatermarkConfig {
  enabled: boolean;
  apply: { preview: boolean; download: boolean; pack: boolean };
  labels: Record<WatermarkState, string>;
  stamp: string;
  footer: string;
  company: string;
  opacity: number;
}
interface SettingsOut {
  config: WatermarkConfig;
  fields: Record<string, string>;
  font: string;
}

const STATES: { key: WatermarkState; label: string; hint: string }[] = [
  { key: "released", label: "最新發行版", hint: "目前有效的正式版本" },
  { key: "unreleased", label: "未發行", hint: "工作中或審核中的版本" },
  { key: "superseded", label: "舊的發行版", hint: "已經有更新的發行版" },
  { key: "obsolete", label: "作廢", hint: "整份文件已作廢" },
];

export default function WatermarkPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [form] = Form.useForm<WatermarkConfig>();
  const [data, setData] = useState<SettingsOut | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [sample, setSample] = useState<string | null>(null);

  const load = useCallback(async () => {
    const s = await api<SettingsOut>("/api/watermark/settings");
    setData(s);
    form.setFieldsValue(s.config);
  }, [form]);

  useEffect(() => {
    if (user.role === "admin") load().catch((e) => message.error(e.message));
  }, [load, message, user.role]);

  useEffect(() => () => {
    if (sample) URL.revokeObjectURL(sample);
  }, [sample]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以修改浮水印設定" />;
  if (!data) return <Spin />;

  async function save() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    setBusy("save");
    try {
      const r = await api<SettingsOut>("/api/watermark/settings", { method: "PUT", json: v });
      setData(r);
      form.setFieldsValue(r.config);
      resetWatermark();
      message.success("已儲存浮水印設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function preview() {
    setBusy("preview");
    try {
      const res = await fetch("/api/watermark/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(auth.token ? { Authorization: `Bearer ${auth.token}` } : {}) },
        body: JSON.stringify(form.getFieldsValue(true)),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => null);
        throw new Error(typeof d?.detail === "string" ? d.detail : "無法產生範例");
      }
      setSample(URL.createObjectURL(await res.blob()));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  const fieldTags = (
    <Space size={[4, 4]} wrap>
      {Object.entries(data.fields).map(([k, label]) => (
        <Tag key={k} style={{ cursor: "default" }}>
          {`{${k}}`} {label}
        </Tag>
      ))}
    </Space>
  );

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title="浮水印設定"
        extra={
          <Space>
            <Button icon={<EyeOutlined />} loading={busy === "preview"} onClick={preview}>
              預覽範例
            </Button>
            <Button type="primary" icon={<SaveOutlined />} loading={busy === "save"} onClick={save}>
              儲存
            </Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="線上預覽、下載與打包的 PDF 會依版本狀態蓋上浮水印（列印也是從預覽印出，所以同樣有浮水印）。"
          description="工程師與管理員可以另外選「下載原檔（無浮水印）」，並記在稽核紀錄；檢視者只能拿到有浮水印的 PDF，DWG、SLDPRT 等 CAD 原檔改給 CAD Worker 轉出的 PDF。"
        />
        {!data.font && <Alert type="warning" showIcon style={{ marginBottom: 16 }} message="伺服器找不到中文字型，浮水印改用內建字型；建議使用官方 Docker 映像或設定 PDM_WATERMARK_FONT。" />}
        <Form form={form} layout="vertical">
          <Row gutter={24}>
            <Col xs={24} md={6}>
              <Form.Item name="enabled" label="啟用浮水印" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col xs={24} md={10}>
              <Form.Item label="套用於">
                <Space>
                  <Form.Item name={["apply", "preview"]} valuePropName="checked" noStyle>
                    <Checkbox>線上預覽（含列印）</Checkbox>
                  </Form.Item>
                  <Form.Item name={["apply", "download"]} valuePropName="checked" noStyle>
                    <Checkbox>下載</Checkbox>
                  </Form.Item>
                  <Form.Item name={["apply", "pack"]} valuePropName="checked" noStyle>
                    <Checkbox>BOM 打包</Checkbox>
                  </Form.Item>
                </Space>
              </Form.Item>
            </Col>
            <Col xs={24} md={8}>
              <Form.Item name="company" label="公司名稱" extra="用在 {company} 欄位">
                <Input maxLength={100} placeholder="例如：某某設計股份有限公司" />
              </Form.Item>
            </Col>
          </Row>
          <Typography.Title level={5}>各狀態的文字（{"{label}"}）</Typography.Title>
          <Row gutter={24}>
            {STATES.map((s) => (
              <Col xs={12} md={6} key={s.key}>
                <Form.Item name={["labels", s.key]} label={s.label} extra={s.hint} rules={[{ required: true, message: "請填寫" }]}>
                  <Input maxLength={40} />
                </Form.Item>
              </Col>
            ))}
          </Row>
          <Row gutter={24}>
            <Col xs={24} md={8}>
              <Form.Item name="stamp" label="中央斜印文字" extra="留空就不印">
                <Input placeholder="{label}" />
              </Form.Item>
            </Col>
            <Col xs={24} md={12}>
              <Form.Item name="footer" label="每頁頁尾文字" extra="留空就不印">
                <Input placeholder="{company}｜{number} {revision} 版｜{user} {datetime} 下載｜{label}" />
              </Form.Item>
            </Col>
            <Col xs={24} md={4}>
              <Form.Item name="opacity" label="斜印透明度">
                <Slider min={0.05} max={0.5} step={0.01} />
              </Form.Item>
            </Col>
          </Row>
          <Typography.Text type="secondary">可用欄位（直接打在文字裡）：</Typography.Text>
          <div style={{ marginTop: 8 }}>{fieldTags}</div>
        </Form>
      </Card>
      {sample && (
        <Card title="範例（尚未儲存的內容也會套用）" size="small">
          <iframe src={sample} title="浮水印範例" style={{ width: "100%", height: 560, border: 0 }} />
        </Card>
      )}
      <ApprovalStampCard />
    </Space>
  );
}
