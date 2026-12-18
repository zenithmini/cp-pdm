"use client";

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Divider, Input, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import LifecycleTag from "@/components/LifecycleTag";
import PartFormModal from "@/components/PartFormModal";
import PreferenceTag from "@/components/PreferenceTag";
import SpecFilter, { type SpecCondition } from "@/components/SpecFilter";
import { api, LIFECYCLE, PART_STATUS, PREFERENCE, STD_STATUS, type Lifecycle, type Part, type PartClass, type PartStatus, type Preference, type Vendor } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const PAGE_SIZE = 20;

export default function PartsPage() {
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [classes, setClasses] = useState<PartClass[]>([]);
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [q, setQ] = useState("");
  const [classId, setClassId] = useState<number | undefined>();
  const [vendorId, setVendorId] = useState<number | undefined>();
  const [status, setStatus] = useState<PartStatus | undefined>("active");
  const [spec, setSpec] = useState<SpecCondition>({});
  const [pref, setPref] = useState<Preference | undefined>();
  const [lifecycle, setLifecycle] = useState<Lifecycle | undefined>();
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ total: number; items: Part[] }>({ total: 0, items: [] });
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);

  useEffect(() => {
    api<PartClass[]>("/api/part-classes").then(setClasses);
    api<Vendor[]>("/api/vendors?active_only=true").then(setVendors);
  }, []);

  const partClass = classes.find((c) => c.id === classId);
  const specKey = JSON.stringify(spec);

  const load = useCallback(async () => {
    setLoading(true);
    const sp = new URLSearchParams({ offset: String((page - 1) * PAGE_SIZE), limit: String(PAGE_SIZE) });
    if (q) sp.set("q", q);
    if (classId) sp.set("part_class_id", String(classId));
    if (vendorId) sp.set("vendor_id", String(vendorId));
    if (status) sp.set("status", status);
    if (pref) sp.set("preference", pref);
    if (lifecycle) sp.set("lifecycle", lifecycle);
    if (specKey !== "{}") sp.set("spec", specKey);
    try {
      setData(await api(`/api/parts?${sp}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [q, classId, vendorId, status, pref, lifecycle, specKey, page, message]);

  useEffect(() => {
    const t = setTimeout(load, 250); // 輸入規格範圍時稍等再查
    return () => clearTimeout(t);
  }, [load]);

  // 選了分類就把它的前幾個規格欄位放進表格
  const specColumns = useMemo(
    () =>
      (partClass?.spec_fields ?? []).slice(0, 5).map((f) => ({
        title: f.unit ? `${f.label}（${f.unit}）` : f.label,
        width: 110,
        render: (_: unknown, p: Part) => (p.specs[f.key] ?? "—") as string,
      })),
    [partClass],
  );

  return (
    <Card
      title="外購件庫"
      extra={
        canEdit(user) && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreating(true)}>
            新增外購件
          </Button>
        )
      }
    >
      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          placeholder="搜尋料號、品名、廠牌、型號"
          allowClear
          style={{ width: 300 }}
          onSearch={(v) => {
            setPage(1);
            setQ(v);
          }}
        />
        <Select
          placeholder="分類"
          allowClear
          style={{ width: 160 }}
          value={classId}
          onChange={(v) => {
            setPage(1);
            setSpec({});
            setClassId(v);
          }}
          options={classes.map((c) => ({ value: c.id, label: c.name }))}
        />
        <Select
          placeholder="供應商"
          allowClear
          showSearch
          optionFilterProp="label"
          style={{ width: 200 }}
          value={vendorId}
          onChange={(v) => {
            setPage(1);
            setVendorId(v);
          }}
          options={vendors.map((v) => ({ value: v.id, label: `${v.code} ${v.name}` }))}
        />
        <Select
          placeholder="狀態"
          allowClear
          style={{ width: 130 }}
          value={status}
          onChange={(v) => {
            setPage(1);
            setStatus(v);
          }}
          options={Object.entries(PART_STATUS).map(([value, s]) => ({ value, label: s.label }))}
        />
        <Select<Preference>
          placeholder="標記"
          allowClear
          style={{ width: 110 }}
          value={pref}
          onChange={(v) => {
            setPage(1);
            setPref(v);
          }}
          options={(["preferred", "restricted", "normal"] as Preference[]).map((k) => ({ value: k, label: PREFERENCE[k].label }))}
        />
        <Select<Lifecycle>
          placeholder="生命週期"
          allowClear
          style={{ width: 140 }}
          value={lifecycle}
          data-testid="parts-lifecycle"
          onChange={(v) => {
            setPage(1);
            setLifecycle(v);
            if (v === "obsolete") setStatus(undefined);
          }}
          options={(Object.keys(LIFECYCLE) as Lifecycle[]).map((k) => ({ value: k, label: LIFECYCLE[k].label }))}
        />
      </Space>
      {partClass && partClass.spec_fields.length > 0 && (
        <>
          <Divider orientation="left" plain style={{ margin: "4px 0 12px" }}>
            <Typography.Text type="secondary">依規格篩選</Typography.Text>
          </Divider>
          <div style={{ marginBottom: 16 }}>
            <SpecFilter
              partClass={partClass}
              value={spec}
              onChange={(v) => {
                setPage(1);
                setSpec(v);
              }}
            />
          </div>
        </>
      )}
      <Table<Part>
        rowKey="id"
        loading={loading}
        dataSource={data.items}
        onRow={(p) => ({ onClick: () => router.push(`/parts/${p.id}`), style: { cursor: "pointer" } })}
        pagination={{ current: page, pageSize: PAGE_SIZE, total: data.total, onChange: setPage, showTotal: (t) => `共 ${t} 筆` }}
        columns={[
          {
            title: "料號",
            dataIndex: "part_number",
            width: 150,
            render: (v, p) => (
              <Link href={`/parts/${p.id}`} onClick={(e) => e.stopPropagation()}>
                {v}
              </Link>
            ),
          },
          {
            title: "品名",
            dataIndex: "name",
            render: (v: string, p) => (
              <span>
                {v} <PreferenceTag mark={p} testid={`part-pref-${p.part_number}`} />
                {p.std_status === "nonstandard" && (
                  <Tag color={STD_STATUS.nonstandard.color} title={p.std_reason} data-testid={`part-std-${p.part_number}`}>
                    非標準
                  </Tag>
                )}
              </span>
            ),
          },
          {
            title: "使用",
            width: 90,
            render: (_, p) => (p.uses ? `${p.uses} 個組立` : <Typography.Text type="secondary">—</Typography.Text>),
          },
          { title: "廠牌", dataIndex: "manufacturer", width: 110 },
          { title: "型號", dataIndex: "model_no", width: 140 },
          ...(partClass ? specColumns : [{ title: "分類", width: 110, render: (_: unknown, p: Part) => p.part_class?.name ?? "—" }]),
          { title: "供應商", width: 140, render: (_, p) => p.vendor?.name ?? "—" },
          {
            title: "單價",
            width: 100,
            align: "right" as const,
            render: (_, p) => (p.unit_price != null ? `${p.unit_price.toLocaleString()} ${p.currency}` : "—"),
          },
          {
            title: "狀態",
            width: 130,
            render: (_, p) =>
              p.lifecycle && p.lifecycle !== "active" ? (
                <span>
                  <LifecycleTag lifecycle={p.lifecycle} testid={`part-lc-${p.part_number}`} />
                  {p.last_buy_date && p.lifecycle === "eol" && (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      最後採購 {p.last_buy_date}
                    </Typography.Text>
                  )}
                </span>
              ) : (
                <Tag color={PART_STATUS[p.status].color}>{PART_STATUS[p.status].label}</Tag>
              ),
          },
        ]}
      />
      <PartFormModal
        open={creating}
        classes={classes}
        vendors={vendors}
        onClose={() => setCreating(false)}
        onSaved={(p) => {
          setCreating(false);
          router.push(`/parts/${p.id}`);
        }}
      />
    </Card>
  );
}
