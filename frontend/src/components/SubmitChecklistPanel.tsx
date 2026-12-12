"use client";

import { Alert, Checkbox, Space, Tag, Typography } from "antd";
import { LESSON_SEVERITY, type SubmitChecklist } from "@/lib/api";

/** 尚未勾選的必勾項目數。 */
export function missingCount(data: SubmitChecklist | null, checked: string[]) {
  if (!data || !data.enabled) return 0;
  const keys = [...data.checklists.flatMap((c) => c.items.filter((i) => i.required).map((i) => i.key)), ...data.lessons.filter((l) => l.required).map((l) => l.key)];
  return keys.filter((k) => !checked.includes(k)).length;
}

/** 送審視窗的「送審前檢查」：適用的檢查表項目與必看設計經驗。 */
export default function SubmitChecklistPanel({
  data,
  checked,
  onChange,
  multi,
}: {
  data: SubmitChecklist;
  checked: string[];
  onChange: (keys: string[]) => void;
  multi: boolean;
}) {
  const toggle = (key: string, on: boolean) => onChange(on ? [...checked, key] : checked.filter((k) => k !== key));
  const missing = missingCount(data, checked);
  const docs = (d: string[]) =>
    multi && d.length > 0 ? (
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        （{d.join("、")}）
      </Typography.Text>
    ) : null;

  return (
    <div style={{ border: "1px solid #f0f0f0", borderRadius: 8, padding: "12px 16px", marginBottom: 16 }} data-testid="submit-checklist">
      <Space style={{ marginBottom: 8, justifyContent: "space-between", width: "100%" }}>
        <Typography.Text strong>送審前檢查</Typography.Text>
        {missing > 0 ? (
          <Tag color={data.enforce ? "red" : "gold"} data-testid="submit-checklist-missing">
            還有 {missing} 項未勾選
          </Tag>
        ) : (
          <Tag color="green">已全部確認</Tag>
        )}
      </Space>
      {data.checklists.map((c) => (
        <div key={c.id} style={{ marginBottom: 10 }}>
          <Typography.Text>
            📋 {c.name} {docs(c.documents)}
          </Typography.Text>
          {c.description && (
            <div>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {c.description}
              </Typography.Text>
            </div>
          )}
          <div style={{ paddingLeft: 20, marginTop: 4 }}>
            {c.items.map((i) => (
              <div key={i.key}>
                <Checkbox checked={checked.includes(i.key)} onChange={(e) => toggle(i.key, e.target.checked)}>
                  {i.text}
                </Checkbox>
              </div>
            ))}
          </div>
        </div>
      ))}
      {data.lessons.length > 0 && (
        <div>
          <Typography.Text>💡 設計經驗 {docs([...new Set(data.lessons.flatMap((l) => l.documents))])}</Typography.Text>
          <div style={{ paddingLeft: 20, marginTop: 4 }}>
            {data.lessons.map((l) => {
              const body = (
                <span>
                  <Tag color={LESSON_SEVERITY[l.severity].color}>{LESSON_SEVERITY[l.severity].label}</Tag>
                  <a href={`/lessons?q=${encodeURIComponent(l.number)}`} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>
                    {l.number}
                  </a>{" "}
                  {l.title}
                  {l.recommendation && (
                    <div style={{ color: "#595959", fontSize: 13, whiteSpace: "pre-wrap" }}>下次怎麼做：{l.recommendation}</div>
                  )}
                </span>
              );
              return (
                <div key={l.key} style={{ marginBottom: 6 }}>
                  {l.required ? (
                    <Checkbox checked={checked.includes(l.key)} onChange={(e) => toggle(l.key, e.target.checked)}>
                      {body}
                    </Checkbox>
                  ) : (
                    <div style={{ paddingLeft: 24 }}>{body}</div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
      {missing > 0 && (
        <Alert
          type={data.enforce ? "error" : "warning"}
          showIcon
          style={{ marginTop: 8 }}
          message={data.enforce ? "勾選全部必勾項目後才能送出" : "建議逐項確認；未勾選仍可送出，審核者會看到哪些沒勾"}
        />
      )}
    </div>
  );
}
