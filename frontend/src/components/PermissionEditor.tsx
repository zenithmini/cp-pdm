"use client";

import { Radio, Space, Table, Tag, Typography } from "antd";
import type { ModuleKey, PermissionModules, PermLevel } from "@/lib/api";

type Perms = Partial<Record<ModuleKey, PermLevel>>;

/** 職務權限表格（P104）：每個模組選一個等級。給 Form.Item 用，value 只含有權限的模組。 */
export default function PermissionEditor({ value = {}, onChange, meta }: { value?: Perms; onChange?: (v: Perms) => void; meta: PermissionModules }) {
  const set = (key: ModuleKey, level: PermLevel | "none") => {
    const next = { ...value };
    if (level === "none") delete next[key];
    else next[key] = level;
    onChange?.(next);
  };
  return (
    <Space direction="vertical" style={{ width: "100%" }}>
      <Space wrap size={6} data-testid="perm-templates">
        <Typography.Text type="secondary">套用範本：</Typography.Text>
        {meta.templates.map((t) => (
          <Tag.CheckableTag key={t.key} checked={false} onChange={() => onChange?.({ ...t.permissions })}>
            <span title={t.description} data-testid={`perm-tpl-${t.key}`} style={{ textDecoration: "underline" }}>
              {t.name}
            </span>
          </Tag.CheckableTag>
        ))}
        <Tag.CheckableTag checked={false} onChange={() => onChange?.({})}>
          <span style={{ textDecoration: "underline" }}>全部清除</span>
        </Tag.CheckableTag>
      </Space>
      <Table
        rowKey="key"
        size="small"
        pagination={false}
        dataSource={meta.modules}
        scroll={{ x: 560 }}
        columns={[
          {
            title: "模組",
            render: (_, m) => (
              <>
                {m.label}
                <br />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {m.description}
                </Typography.Text>
              </>
            ),
          },
          {
            title: "權限",
            width: 310,
            render: (_, m) => (
              <Radio.Group
                size="small"
                optionType="button"
                buttonStyle="solid"
                value={value[m.key] ?? "none"}
                onChange={(e) => set(m.key, e.target.value)}
                options={meta.levels.map((l) => ({ value: l.key, label: l.label }))}
                data-testid={`perm-${m.key}`}
              />
            ),
          },
        ]}
      />
    </Space>
  );
}
