"use client";

import { EyeOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Form, Input, InputNumber, Radio, Row, Space, Spin, Switch } from "antd";
import { useCallback, useEffect, useState } from "react";
import { api, auth, STAMP_CORNERS, type ApprovalStampSettings, type StampCorner } from "@/lib/api";

/** 發行核准章設定（P24），放在浮水印設定頁。 */
export default function ApprovalStampCard() {
  const { message } = App.useApp();
  const [form] = Form.useForm<ApprovalStampSettings>();
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [sample, setSample] = useState<string | null>(null);

  const load = useCallback(async () => {
    form.setFieldsValue(await api<ApprovalStampSettings>("/api/approval-stamp/settings"));
    setLoaded(true);
  }, [form]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  useEffect(() => () => {
    if (sample) URL.revokeObjectURL(sample);
  }, [sample]);

  async function save() {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    setBusy("save");
    try {
      form.setFieldsValue(await api<ApprovalStampSettings>("/api/approval-stamp/settings", { method: "PUT", json: v }));
      message.success("已儲存核准章設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function preview() {
    setBusy("preview");
    try {
      const res = await fetch("/api/approval-stamp/preview", {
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

  return (
    <Card
      title="發行核准章"
      data-testid="approval-stamp-card"
      extra={
        <Space>
          <Button icon={<EyeOutlined />} loading={busy === "preview"} onClick={preview} disabled={!loaded}>
            預覽核准章
          </Button>
          <Button type="primary" icon={<SaveOutlined />} loading={busy === "save"} onClick={save} disabled={!loaded}>
            儲存核准章設定
          </Button>
        </Space>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16 }}
        message="已發行版本的 PDF（預覽、下載、BOM 打包、發圖單檔案包）會在指定角落蓋上紅色簽核欄：公司名稱、標題、圖號與版次、審核單號，以及送審人與各關簽核人、日期（代理簽核會標註代理人）。"
        description="簽核內容在發行當下存成快照，之後改名或修改流程都不影響已發行的圖面。原檔不修改：「下載原檔」仍是未蓋章的檔案。公司名稱沿用上方浮水印設定。"
      />
      {!loaded ? (
        <Spin />
      ) : (
        <Form form={form} layout="vertical">
          <Row gutter={24}>
            <Col xs={24} md={6}>
              <Form.Item name="enabled" label="發行後蓋核准章" valuePropName="checked">
                <Switch aria-label="發行後蓋核准章" />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="direct_release" label="管理員直接發行也蓋章" valuePropName="checked" extra="章上顯示「直接發行」與發行人">
                <Switch aria-label="管理員直接發行也蓋章" />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="title" label="章的標題" rules={[{ max: 20, message: "最多 20 字" }]}>
                <Input placeholder="核准發行" />
              </Form.Item>
            </Col>
            <Col xs={24} md={6}>
              <Form.Item name="submitter_label" label="送審人職稱" rules={[{ max: 10, message: "最多 10 字" }]}>
                <Input placeholder="設計" />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={24}>
            <Col xs={24} md={8}>
              <Form.Item name="corner" label="優先位置">
                <Radio.Group optionType="button" options={(Object.keys(STAMP_CORNERS) as StampCorner[]).map((k) => ({ value: k, label: STAMP_CORNERS[k] }))} />
              </Form.Item>
            </Col>
            <Col xs={8} md={4}>
              <Form.Item name="offset_x_mm" label="離左右邊（mm）" rules={[{ required: true, message: "請填寫" }]}>
                <InputNumber min={0} max={300} style={{ width: "100%" }} aria-label="離左右邊" />
              </Form.Item>
            </Col>
            <Col xs={8} md={4}>
              <Form.Item name="offset_y_mm" label="離上下邊（mm）" extra="預設避開標題欄" rules={[{ required: true, message: "請填寫" }]}>
                <InputNumber min={0} max={300} style={{ width: "100%" }} aria-label="離上下邊" />
              </Form.Item>
            </Col>
            <Col xs={8} md={4}>
              <Form.Item name="width_mm" label="章的寬度（mm）" rules={[{ required: true, message: "請填寫" }]}>
                <InputNumber min={40} max={150} style={{ width: "100%" }} aria-label="章的寬度" />
              </Form.Item>
            </Col>
            <Col xs={24} md={4}>
              <Form.Item name="pages" label="蓋在">
                <Radio.Group
                  options={[
                    { value: "first", label: "第一頁" },
                    { value: "all", label: "每一頁" },
                  ]}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item
            name="avoid_content"
            label="自動避開圖面內容"
            valuePropName="checked"
            extra="蓋章前先看頁面上的線條與文字，找優先位置附近的空白處；整頁都畫滿、找不到空白時蓋在優先位置"
          >
            <Switch aria-label="自動避開圖面內容" />
          </Form.Item>
        </Form>
      )}
      {sample && <iframe src={sample} title="核准章範例" style={{ width: "100%", height: 560, border: 0 }} />}
    </Card>
  );
}
