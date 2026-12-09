"use client";

import { MinusCircleOutlined, PlusOutlined } from "@ant-design/icons";
import { Button, Form, Input, Space } from "antd";

/** 自訂屬性（料號、材質、廠牌型號…）的鍵值輸入，放在 Form 內使用，欄位名稱為 attrs */
export default function AttributesInput() {
  return (
    <Form.List name="attrs">
      {(fields, { add, remove }) => (
        <>
          {fields.map(({ key, name }) => (
            <Space key={key} align="baseline" style={{ display: "flex" }}>
              <Form.Item name={[name, "key"]} rules={[{ required: true, message: "請輸入屬性名稱" }]}>
                <Input placeholder="屬性（例：料號）" />
              </Form.Item>
              <Form.Item name={[name, "value"]}>
                <Input placeholder="值（例：P-1001）" />
              </Form.Item>
              <MinusCircleOutlined onClick={() => remove(name)} />
            </Space>
          ))}
          <Button type="dashed" onClick={() => add()} icon={<PlusOutlined />}>
            新增屬性
          </Button>
        </>
      )}
    </Form.List>
  );
}

export function attrsToObject(attrs?: { key: string; value?: string }[]) {
  return Object.fromEntries((attrs ?? []).filter((a) => a?.key).map((a) => [a.key.trim(), a.value ?? ""]));
}

export function objectToAttrs(obj: Record<string, string>) {
  return Object.entries(obj ?? {}).map(([key, value]) => ({ key, value: String(value) }));
}
