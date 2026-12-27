"use client";

import { Alert, Checkbox, Col, Form, Input, InputNumber, Row, Segmented, Space, Switch, Table, Tag, Typography } from "antd";

export interface DataClass {
  key: string;
  label: string;
  hint: string;
}
export interface AiImpact {
  feature: string;
  label: string;
  provider: string;
  state: "off" | "ok" | "local" | "blocked";
  blocked: string[];
}

const PRESET_LABEL: Record<string, string> = { local: "只用本機", library: "規範與型錄可上雲", all: "全部可上雲" };
const STATE = {
  ok: { color: "green", text: "可使用" },
  local: { color: "blue", text: "改用本機" },
  blocked: { color: "red", text: "停用" },
  off: { color: "default", text: "未開啟" },
} as const;

function ClassPicker({ value = [], onChange, classes, presets }: {
  value?: string[];
  onChange?: (v: string[]) => void;
  classes: DataClass[];
  presets: Record<string, string[]>;
}) {
  const same = (a: string[]) => a.length === value.length && a.every((x) => value.includes(x));
  const preset = Object.keys(presets).find((k) => same(presets[k])) ?? "custom";
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Segmented
        value={preset}
        onChange={(k) => k !== "custom" && onChange?.(presets[k as string])}
        options={[...Object.keys(presets).map((k) => ({ value: k, label: PRESET_LABEL[k] ?? k })), ...(preset === "custom" ? [{ value: "custom", label: "自訂" }] : [])]}
        data-testid="ai-preset"
      />
      <Checkbox.Group value={value} onChange={(v) => onChange?.(v as string[])} style={{ width: "100%" }}>
        <Row gutter={[16, 8]}>
          {classes.map((c) => (
            <Col xs={24} md={12} key={c.key}>
              <Checkbox value={c.key} data-testid={`cloud-${c.key}`}>
                {c.label}
                <Typography.Text type="secondary" style={{ display: "block", fontSize: 12 }}>{c.hint}</Typography.Text>
              </Checkbox>
            </Col>
          ))}
        </Row>
      </Checkbox.Group>
    </Space>
  );
}

/** AI 設定：哪些資料可以送到公司外面（P107）。放在設定表單裡面。 */
export default function AiDataPolicy({ classes, presets, impact, reviewed }: {
  classes: DataClass[];
  presets: Record<string, string[]>;
  impact: AiImpact[];
  reviewed: boolean;
}) {
  const hit = impact.filter((x) => x.state === "blocked" || x.state === "local");
  return (
    <>
      {!reviewed && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          data-testid="ai-policy-review"
          message="請先決定哪些資料可以送到公司外面的 AI"
          description={
            hit.length
              ? `目前只開放規範與型錄，下列功能會受影響：${hit.map((x) => x.label).join("、")}。確認後按「儲存」。`
              : "目前只開放規範與型錄。確認後按「儲存」。"
          }
        />
      )}
      <Form.Item name="cloud_data" label="可以送到外部 AI 的資料" extra="沒勾選的資料只會用本機模型。手動模式會把內容貼到外部對話，同樣受限。">
        <ClassPicker classes={classes} presets={presets} />
      </Form.Item>
      <Row gutter={24}>
        <Col xs={24} md={8}>
          <Form.Item name="local_fallback" label="不能送外部時改用本機模型" valuePropName="checked" extra="公司有 Ollama 主機時才開啟">
            <Switch data-testid="local-fallback" />
          </Form.Item>
        </Col>
        <Col xs={24} md={8}>
          <Form.Item name={["models", "ollama_vision"]} label="本機看圖模型" extra="例如 qwen3-vl；留空表示本機不能看圖">
            <Input />
          </Form.Item>
        </Col>
        <Col xs={24} md={8}>
          <Form.Item name="chat_days" label="AI 對話保存天數" extra="超過天數沒有使用就自動刪除">
            <InputNumber min={7} max={3650} style={{ width: "100%" }} />
          </Form.Item>
        </Col>
      </Row>
      <Table<AiImpact>
        rowKey="feature"
        size="small"
        pagination={false}
        style={{ marginBottom: 24 }}
        title={() => "目前儲存的設定對各功能的影響"}
        dataSource={impact.filter((x) => x.state !== "off")}
        locale={{ emptyText: "AI 尚未開啟" }}
        columns={[
          { title: "功能", dataIndex: "label" },
          { title: "狀態", width: 110, render: (_, x) => <Tag color={STATE[x.state].color}>{STATE[x.state].text}</Tag> },
          { title: "不能送外部的資料", render: (_, x) => x.blocked.join("、") || "—" },
        ]}
      />
    </>
  );
}
