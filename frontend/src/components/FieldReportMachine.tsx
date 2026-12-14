"use client";

import { EditOutlined } from "@ant-design/icons";
import { App, Button, Select, Space, Typography } from "antd";
import Link from "next/link";
import { useRef, useState } from "react";
import { api, type FieldReport, type MachineList } from "@/lib/api";

/** 現場回報的機台：顯示回報人填的序號與對應的機台，設計單位可以指定或更正。 */
export default function FieldReportMachine({
  report,
  editable,
  onChange,
}: {
  report: FieldReport;
  editable: boolean;
  onChange: (r: FieldReport) => void;
}) {
  const { message } = App.useApp();
  const [editing, setEditing] = useState(false);
  const [options, setOptions] = useState<{ value: number; label: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>();

  function search(q: string) {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      setLoading(true);
      try {
        const r = await api<MachineList>(`/api/machines?q=${encodeURIComponent(q)}`);
        setOptions(r.items.slice(0, 30).map((m) => ({ value: m.id, label: `${m.serial}${m.customer ? `（${m.customer}）` : ""}` })));
      } catch {
        setOptions([]);
      } finally {
        setLoading(false);
      }
    }, 250);
  }

  async function save(machineId: number | null) {
    try {
      onChange(await api<FieldReport>(`/api/field-reports/${report.id}/machine`, { method: "PUT", json: { machine_id: machineId } }));
      setEditing(false);
      message.success(machineId ? "已指定機台" : "已清除機台");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (editing) {
    return (
      <Select
        autoFocus
        showSearch
        allowClear
        filterOption={false}
        loading={loading}
        options={options}
        placeholder="輸入序號或客戶搜尋"
        style={{ width: 240 }}
        onFocus={() => search(report.machine_serial_text ?? "")}
        onSearch={search}
        onChange={(v) => save((v as number | undefined) ?? null)}
        onBlur={() => setEditing(false)}
        data-testid="fr-machine-select"
      />
    );
  }
  return (
    <Space size={4} data-testid="fr-machine">
      {report.machine ? (
        <Link href={`/machines/${report.machine.id}`}>{report.machine.serial}</Link>
      ) : report.machine_serial_text ? (
        <Typography.Text type="warning">{report.machine_serial_text}（系統裡沒有這台）</Typography.Text>
      ) : (
        "—"
      )}
      {editable && <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setEditing(true)} aria-label="指定機台" />}
    </Space>
  );
}
