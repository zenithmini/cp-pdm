"use client";

import { BellOutlined, CheckCircleFilled, CloseCircleFilled, MailOutlined, ReloadOutlined, SyncOutlined, WarningFilled } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, List, Space, Spin, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import { useCallback, useEffect, useState } from "react";
import { api, ROLES, type Role } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";
import FieldReportSettingsCard from "@/components/FieldReportSettingsCard";
import ShopSettingsCard from "@/components/ShopSettingsCard";
import AssemblySettingsCard from "@/components/AssemblySettingsCard";
import ShipDocsSettingsCard from "@/components/ShipDocsSettingsCard";
import ServiceSettingsCard from "@/components/ServiceSettingsCard";
import GaugeSettingsCard from "@/components/GaugeSettingsCard";
import SpcSettingsCard from "@/components/SpcSettingsCard";
import QualitySettingsCard from "@/components/QualitySettingsCard";
import SlowRequestsCard from "@/components/SlowRequestsCard";
import MarkupSettingsCard from "@/components/MarkupSettingsCard";
import PortalSettingsCard from "@/components/PortalSettingsCard";
import CalcSettingsCard from "@/components/CalcSettingsCard";
import DesignReviewSettingsCard from "@/components/DesignReviewSettingsCard";
import FmeaSettingsCard from "@/components/FmeaSettingsCard";
import ReuseSettingsCard from "@/components/ReuseSettingsCard";
import RequirementSettingsCard from "@/components/RequirementSettingsCard";
import TimesheetSettingsCard from "@/components/TimesheetSettingsCard";
import EcnEffectivitySettingsCard from "@/components/EcnEffectivitySettingsCard";
import MachineSettingsCard from "@/components/MachineSettingsCard";
import PartEolSettingsCard from "@/components/PartEolSettingsCard";
import LessonSettingsCard from "@/components/LessonSettingsCard";
import PaperSettingsCard from "@/components/PaperSettingsCard";
import SubmittalSettingsCard from "@/components/SubmittalSettingsCard";
import TitleblockSettingsCard from "@/components/TitleblockSettingsCard";

type Level = "ok" | "warn" | "error";
interface StatusItem {
  key: string;
  label: string;
  status: Level;
  message: string;
  hint: string;
}
interface SystemStatus {
  status: Level;
  checked_at: string;
  items: StatusItem[];
}

const LEVEL: Record<Level, { icon: React.ReactNode; color: string; text: string }> = {
  ok: { icon: <CheckCircleFilled style={{ color: "#52c41a" }} />, color: "success", text: "正常" },
  warn: { icon: <WarningFilled style={{ color: "#faad14" }} />, color: "warning", text: "注意" },
  error: { icon: <CloseCircleFilled style={{ color: "#ff4d4f" }} />, color: "error", text: "異常" },
};

interface LdapTest {
  service_bind: boolean;
  found: boolean;
  error?: string;
  dn?: string;
  display_name?: string;
  email?: string;
  disabled?: boolean;
  groups?: string[];
  role?: Role | null;
}

/** AD 設定檢查：測試帳號、立即同步 */
function LdapTools({ onSynced }: { onSynced: () => void }) {
  const { message } = App.useApp();
  const [username, setUsername] = useState("");
  const [result, setResult] = useState<LdapTest | null>(null);
  const [busy, setBusy] = useState<"test" | "sync" | null>(null);

  async function test() {
    setBusy("test");
    try {
      setResult(await api<LdapTest>("/api/system/test-ldap", { method: "POST", json: { username } }));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function sync() {
    setBusy("sync");
    try {
      const r = await api<{ created: number; updated: number; disabled: number }>("/api/system/ldap-sync", { method: "POST" });
      message.success(`同步完成：新增 ${r.created}、更新 ${r.updated}、停用 ${r.disabled} 人`);
      onSynced();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card
      title="AD 登入"
      extra={
        <Button icon={<SyncOutlined />} loading={busy === "sync"} onClick={sync}>
          立即同步
        </Button>
      }
    >
      <Space.Compact style={{ width: 420 }}>
        <Input
          placeholder="輸入 AD 帳號測試，例 wang.xm"
          aria-label="測試 AD 帳號"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          onPressEnter={test}
        />
        <Button type="primary" loading={busy === "test"} onClick={test}>
          測試 AD 帳號
        </Button>
      </Space.Compact>
      {result && (
        <div style={{ marginTop: 16 }} data-testid="ldap-test-result">
          {!result.service_bind ? (
            <Alert type="error" showIcon message="服務帳號無法連線 AD" description={result.error} />
          ) : !result.found ? (
            <Alert type="warning" showIcon message="服務帳號正常，但找不到這個帳號" description="確認帳號名稱與 PDM_LDAP_USER_FILTER、PDM_LDAP_BASE_DN" />
          ) : (
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="DN">{result.dn}</Descriptions.Item>
              <Descriptions.Item label="姓名／Email">
                {result.display_name}　{result.email || "（AD 沒有 Email）"}
              </Descriptions.Item>
              <Descriptions.Item label="PDM 角色">
                {result.disabled ? (
                  <Tag color="red">AD 帳號已停用</Tag>
                ) : result.role ? (
                  <Tag color="green">{ROLES[result.role]}</Tag>
                ) : (
                  <Tag color="red">不在任何 PDM 角色群組，不能登入</Tag>
                )}
              </Descriptions.Item>
              <Descriptions.Item label="所屬群組（含巢狀）">
                {result.groups?.length ? result.groups.map((g) => <div key={g}>{g}</div>) : "—"}
              </Descriptions.Item>
            </Descriptions>
          )}
        </div>
      )}
    </Card>
  );
}

/** 系統狀態：資料庫、檔案儲存、背景工作、Email、備份、CAD Worker、AI */
export default function SystemPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [data, setData] = useState<SystemStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [mailing, setMailing] = useState(false);
  const [reminding, setReminding] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await api<SystemStatus>("/api/system/status"));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    if (user.role === "admin") load();
  }, [user.role, load]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以查看系統狀態" />;
  if (!data) return <Spin />;

  async function testEmail() {
    setMailing(true);
    try {
      const r = await api<{ sent_to: string }>("/api/system/test-email", { method: "POST" });
      message.success(`已寄出測試信到 ${r.sent_to}`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setMailing(false);
    }
  }

  async function runReminders() {
    setReminding(true);
    try {
      const r = await api<{ due_soon: number; overdue: number; weekly: number; transmittal_overdue: number }>("/api/system/deliverable-reminders", {
        method: "POST",
      });
      message.success(
        `已執行每日提醒：交付即將到期 ${r.due_soon}、交付逾期 ${r.overdue}、每週彙整 ${r.weekly}、發圖逾期未回覆 ${r.transmittal_overdue}`,
      );
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setReminding(false);
    }
  }

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Alert
        type={LEVEL[data.status].color as "success" | "warning" | "error"}
        showIcon
        message={data.status === "ok" ? "所有項目正常" : data.status === "warn" ? "有項目需要注意" : "有項目異常，請盡快處理"}
        description={`檢查時間：${dayjs(data.checked_at).format("YYYY-MM-DD HH:mm:ss")}`}
      />
      <Card
        title="系統狀態"
        extra={
          <Space>
            <Button icon={<MailOutlined />} loading={mailing} onClick={testEmail}>
              寄測試信給我
            </Button>
            <Tooltip title="交付到期／逾期提醒與發圖單逾期未回覆提醒；平常每天自動執行一次，同一階段不會重複提醒">
              <Button icon={<BellOutlined />} loading={reminding} onClick={runReminders}>
                立即執行每日提醒
              </Button>
            </Tooltip>
            <Button icon={<ReloadOutlined />} loading={loading} onClick={load}>
              重新檢查
            </Button>
          </Space>
        }
      >
        <List<StatusItem>
          dataSource={data.items}
          renderItem={(it) => (
            <List.Item data-testid={`status-${it.key}`} extra={<Tag color={LEVEL[it.status].color}>{LEVEL[it.status].text}</Tag>}>
              <List.Item.Meta
                avatar={LEVEL[it.status].icon}
                title={it.label}
                description={
                  <>
                    <div>{it.message}</div>
                    {it.hint && it.status !== "ok" && <Typography.Text type="secondary">處理建議：{it.hint}</Typography.Text>}
                  </>
                }
              />
            </List.Item>
          )}
        />
      </Card>
      {data.items.some((i) => i.key === "ldap" && !i.message.startsWith("未啟用")) && <LdapTools onSynced={load} />}
      <SlowRequestsCard />
      <MarkupSettingsCard />
      <TitleblockSettingsCard />
      <FieldReportSettingsCard />
      <ShopSettingsCard />
      <AssemblySettingsCard />
      <ShipDocsSettingsCard />
      <ServiceSettingsCard />
      <QualitySettingsCard />
      <GaugeSettingsCard />
      <SpcSettingsCard />
      <PortalSettingsCard />
      <SubmittalSettingsCard />
      <PaperSettingsCard />
      <LessonSettingsCard />
      <CalcSettingsCard />
      <DesignReviewSettingsCard />
      <FmeaSettingsCard />
      <ReuseSettingsCard />
      <RequirementSettingsCard />
      <TimesheetSettingsCard />
      <EcnEffectivitySettingsCard />
      <MachineSettingsCard />
      <PartEolSettingsCard />
    </Space>
  );
}
