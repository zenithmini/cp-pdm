"use client";

import { ArrowLeftOutlined, DownloadOutlined, SearchOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Drawer, Empty, Grid, Input, List, Segmented, Select, Space, Spin, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, authUrl, formatSize } from "@/lib/api";
import type { ArchiveDetail, ArchiveInfo, ArchiveItem, LegacyKind } from "@/lib/legacy";

const LABEL: Partial<Record<LegacyKind, string>> = { project: "專案", task: "工作", issue: "問題", form: "設計變更單", report: "週報", overtime: "加班" };

function Detail({ id, onOpen, onBack, onClose }: { id: number; onOpen: (id: number) => void; onBack?: () => void; onClose: () => void }) {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [d, setD] = useState<ArchiveDetail | null>(null);
  useEffect(() => {
    setD(null);
    api<ArchiveDetail>(`/api/archive/items/${id}`).then(setD).catch((e) => message.error(e.message));
  }, [id, message]);
  return (
    <Drawer
      open
      onClose={onClose}
      width={wide ? 680 : "100%"}
      title={
        <Space>
          {onBack && <Button type="text" size="small" icon={<ArrowLeftOutlined />} onClick={onBack} aria-label="上一層" />}
          {d ? d.title : "讀取中"}
        </Space>
      }
      data-testid="archive-detail"
    >
      {!d ? (
        <Spin />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Space wrap>
            <Tag>{LABEL[d.kind]}</Tag>
            <Tag color="blue">{d.status}</Tag>
            {d.link ? <Link href={d.link}>已帶入 PDM，開啟</Link> : <Typography.Text type="secondary">{d.reason}</Typography.Text>}
          </Space>
          <Descriptions
            size="small"
            bordered
            column={1}
            items={[
              ...(d.project ? [{ key: "p", label: "專案", children: d.project }] : []),
              ...(d.owner ? [{ key: "o", label: "負責人", children: d.owner }] : []),
              ...d.fields.map((f) => ({ key: f.label, label: f.label, children: f.value })),
            ]}
          />
          {d.texts.map((t) => (
            <div key={t.label}>
              <Typography.Text strong>{t.label}</Typography.Text>
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{t.text}</Typography.Paragraph>
            </div>
          ))}
          {d.sections.map((s) => (
            <div key={s.title}>
              <Typography.Text strong>{s.title}（{s.rows.length}）</Typography.Text>
              <ul style={{ margin: "4px 0 0", paddingInlineStart: 18 }}>{s.rows.map((r, i) => <li key={i}>{r}</li>)}</ul>
            </div>
          ))}
          {d.files.length > 0 && (
            <div>
              <Typography.Text strong>附件</Typography.Text>
              <List
                size="small"
                dataSource={d.files}
                renderItem={(f) => (
                  <List.Item>
                    <a href={authUrl(`/api/archive/files/${f.id}`)}><DownloadOutlined /> {f.name}</a>
                    <Typography.Text type="secondary">{[formatSize(f.size), f.by, f.at].filter(Boolean).join("・")}</Typography.Text>
                  </List.Item>
                )}
              />
            </div>
          )}
          {d.related.length > 0 && (
            <div>
              <Typography.Text strong>{d.kind === "issue" ? "相關工作" : "內容"}</Typography.Text>
              <List
                size="small"
                dataSource={d.related}
                pagination={d.related.length > 30 ? { pageSize: 30, size: "small" } : false}
                renderItem={(r) => (
                  <List.Item>
                    <Space wrap size={6}>
                      <Tag style={{ marginInlineEnd: 0 }}>{LABEL[r.kind]}</Tag>
                      <a onClick={() => onOpen(r.id)}>{r.title}</a>
                    </Space>
                    <Typography.Text type="secondary">{[r.status, r.owner, r.day].filter(Boolean).join("・")}</Typography.Text>
                  </List.Item>
                )}
              />
            </div>
          )}
        </Space>
      )}
    </Drawer>
  );
}

/** 舊系統封存（P108）：已結案的專案與歷史資料，只能查詢。 */
export default function ArchivePage() {
  const { message } = App.useApp();
  const wide = Grid.useBreakpoint().md;
  const [info, setInfo] = useState<ArchiveInfo | null>(null);
  const [kind, setKind] = useState<LegacyKind>("project");
  const [project, setProject] = useState<string>();
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ items: ArchiveItem[]; total: number; size: number } | null>(null);
  const [trail, setTrail] = useState<number[]>([]);
  useEffect(() => {
    api<ArchiveInfo>("/api/archive").then(setInfo).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(() => {
    if (!info?.available) return;
    let live = true;
    const t = setTimeout(() => {
      const sp = new URLSearchParams({ kind, q, page: String(page) });
      if (project) sp.set("project", project);
      api<{ items: ArchiveItem[]; total: number; size: number }>(`/api/archive/items?${sp}`).then((r) => live && setData(r)).catch((e) => message.error(e.message));
    }, 200);
    return () => {
      live = false;
      clearTimeout(t);
    };
  }, [info, kind, q, project, page, message]);

  if (!info) return <Spin />;
  const byProject = kind === "task" || kind === "issue" || kind === "form" || kind === "overtime";
  const pick = (k: LegacyKind) => {
    setKind(k);
    setPage(1);
    setData(null);
  };
  return (
    <Card title="舊系統封存">
      {!info.available ? (
        <Empty description="還沒有匯入舊系統的資料" />
      ) : (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Typography.Text type="secondary">
            研發課專案管理系統已結案的專案、取消的工作與歷史紀錄，只能查詢，不能修改。資料截至 {info.backup_at}。
          </Typography.Text>
          {info.trial && <Alert type="warning" showIcon message="目前是試匯資料，正式匯入後會更新" />}
          <div style={{ overflowX: "auto" }}>
            <Segmented value={kind} onChange={(v) => pick(v as LegacyKind)} options={info.kinds.map((k) => ({ value: k.key, label: `${LABEL[k.key]} ${k.count}` }))} data-testid="archive-kinds" />
          </div>
          <Space wrap>
            <Input allowClear prefix={<SearchOutlined />} placeholder="搜尋名稱與內容" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} style={{ width: 240 }} data-testid="archive-q" />
            {byProject && (
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="全部專案"
                value={project}
                onChange={(v) => { setProject(v); setPage(1); }}
                style={{ width: 260 }}
                options={info.projects?.map((p) => ({ value: p.id, label: p.title }))}
              />
            )}
          </Space>
          <Table<ArchiveItem>
            rowKey="id"
            size="small"
            loading={!data}
            dataSource={data?.items ?? []}
            onRow={(r) => ({ onClick: () => setTrail([r.id]), style: { cursor: "pointer" } })}
            pagination={{ current: page, pageSize: data?.size ?? 50, total: data?.total ?? 0, onChange: setPage, showSizeChanger: false, hideOnSinglePage: true }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="沒有符合的資料" /> }}
            data-testid="archive-list"
            columns={
              wide
                ? [
                    { title: "名稱", render: (_, r) => <a>{r.title}</a> },
                    ...(byProject && kind !== "issue" ? [{ title: "專案", width: 220, dataIndex: "project" }] : []),
                    { title: "狀態", width: 110, dataIndex: "status" },
                    { title: "負責人", width: 100, dataIndex: "owner" },
                    { title: "日期", width: 110, dataIndex: "day" },
                    { title: "封存原因", width: 200, render: (_, r) => <Typography.Text type="secondary">{r.reason}</Typography.Text> },
                  ]
                : [
                    {
                      title: "名稱",
                      render: (_, r) => (
                        <Space direction="vertical" size={0}>
                          <a>{r.title}</a>
                          <Typography.Text type="secondary">{[r.status, r.owner, r.day, r.project].filter(Boolean).join("・")}</Typography.Text>
                        </Space>
                      ),
                    },
                  ]
            }
          />
        </Space>
      )}
      {trail.length > 0 && (
        <Detail
          id={trail[trail.length - 1]}
          onOpen={(id) => setTrail([...trail, id])}
          onBack={trail.length > 1 ? () => setTrail(trail.slice(0, -1)) : undefined}
          onClose={() => setTrail([])}
        />
      )}
    </Card>
  );
}
