"use client";

import {
  ApiOutlined,
  AppstoreOutlined,
  AuditOutlined,
  BookOutlined,
  CheckSquareOutlined,
  ClusterOutlined,
  CloudServerOutlined,
  DashboardOutlined,
  DiffOutlined,
  InboxOutlined,
  PartitionOutlined,
  RobotOutlined,
  SettingOutlined,
  FileSearchOutlined,
  FolderOutlined,
  FormOutlined,
  LockOutlined,
  LogoutOutlined,
  ShopOutlined,
  TagsOutlined,
  TeamOutlined,
  UserSwitchOutlined,
} from "@ant-design/icons";
import { Badge, Button, Layout, Menu, Space, Spin, Typography } from "antd";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import NotificationBell from "@/components/NotificationBell";
import { api, auth, ROLES, type User } from "@/lib/api";
import { useAiStatus } from "@/lib/ai";
import { SessionContext } from "@/lib/session";

function Shell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const [user, setUser] = useState<User | null>(null);
  const [inbox, setInbox] = useState(0);
  const aiStatus = useAiStatus(!!user);

  useEffect(() => {
    if (!auth.token) {
      router.replace("/login");
      return;
    }
    // 先補發下載用 Cookie（檔案連結、縮圖、預覽靠它，網址不帶登入憑證），再載入使用者
    api("/api/auth/session", { method: "POST" })
      .then(() => api<User>("/api/auth/me"))
      .then(setUser)
      .catch(() => router.replace("/login"));
  }, [router]);

  const refreshInbox = useCallback(() => {
    api<{ count: number }>("/api/reviews/inbox/count")
      .then((r) => setInbox(r.count))
      .catch(() => {});
  }, []);

  // 換頁或每 60 秒更新待辦數
  useEffect(() => {
    if (!user) return;
    refreshInbox();
    const t = setInterval(refreshInbox, 60_000);
    window.addEventListener("pdm:inbox-changed", refreshInbox);
    return () => {
      clearInterval(t);
      window.removeEventListener("pdm:inbox-changed", refreshInbox);
    };
  }, [user, pathname, refreshInbox]);

  if (!user) {
    return (
      <div style={{ minHeight: "100vh", display: "grid", placeItems: "center" }}>
        <Spin size="large" />
      </div>
    );
  }

  const sections = [
    "ai-settings",
    "ai",
    "standards",
    "forms",
    "parts",
    "vendors",
    "part-classes",
    "projects",
    "users",
    "reviews",
    "changes",
    "delegations",
    "groups",
    "workflows",
    "audit",
    "api-keys",
    "cad-worker",
    "system",
  ];
  const selected =
    pathname === "/documents" && search.get("mine") === "1"
      ? "mine"
      : pathname === "/reviews" && search.get("tab") === "inbox"
        ? "inbox"
        : (sections.find((s) => pathname.startsWith(`/${s}`)) ?? "documents");

  const items = [
    {
      type: "group" as const,
      label: "文件",
      children: [
        { key: "documents", icon: <FileSearchOutlined />, label: <Link href="/documents">文件庫</Link> },
        { key: "mine", icon: <LockOutlined />, label: <Link href="/documents?mine=1">我簽出的文件</Link> },
        { key: "standards", icon: <BookOutlined />, label: <Link href="/standards">設計規範</Link> },
        { key: "forms", icon: <FormOutlined />, label: <Link href="/forms">表單範本</Link> },
        ...(aiStatus && aiStatus.features.ask.mode !== "off"
          ? [{ key: "ai", icon: <RobotOutlined />, label: <Link href="/ai">AI 助理</Link> }]
          : []),
      ],
    },
    {
      type: "group" as const,
      label: "流程",
      children: [
        {
          key: "inbox",
          icon: <InboxOutlined />,
          label: (
            <Link href="/reviews?tab=inbox">
              <Space>
                我的待辦
                {inbox > 0 && <Badge count={inbox} size="small" />}
              </Space>
            </Link>
          ),
        },
        { key: "reviews", icon: <CheckSquareOutlined />, label: <Link href="/reviews">審核單</Link> },
        { key: "changes", icon: <DiffOutlined />, label: <Link href="/changes">變更管理 ECR/ECN</Link> },
        { key: "delegations", icon: <UserSwitchOutlined />, label: <Link href="/delegations">代理人設定</Link> },
      ],
    },
    {
      type: "group" as const,
      label: "外購件",
      children: [
        { key: "parts", icon: <AppstoreOutlined />, label: <Link href="/parts">外購件庫</Link> },
        { key: "vendors", icon: <ShopOutlined />, label: <Link href="/vendors">供應商</Link> },
        ...(user.role === "admin"
          ? [{ key: "part-classes", icon: <TagsOutlined />, label: <Link href="/part-classes">外購件分類</Link> }]
          : []),
      ],
    },
    {
      type: "group" as const,
      label: "設定",
      children: [
        { key: "projects", icon: <FolderOutlined />, label: <Link href="/projects">專案與分類</Link> },
        ...(user.role === "admin"
          ? [
              { key: "users", icon: <TeamOutlined />, label: <Link href="/users">使用者管理</Link> },
              { key: "groups", icon: <ClusterOutlined />, label: <Link href="/groups">群組／職務</Link> },
              { key: "workflows", icon: <PartitionOutlined />, label: <Link href="/workflows">審核流程</Link> },
              { key: "audit", icon: <AuditOutlined />, label: <Link href="/audit">稽核紀錄</Link> },
              { key: "api-keys", icon: <ApiOutlined />, label: <Link href="/api-keys">API 金鑰</Link> },
              { key: "cad-worker", icon: <CloudServerOutlined />, label: <Link href="/cad-worker">CAD Worker</Link> },
              { key: "system", icon: <DashboardOutlined />, label: <Link href="/system">系統狀態</Link> },
              { key: "ai-settings", icon: <SettingOutlined />, label: <Link href="/ai-settings">AI 設定</Link> },
            ]
          : []),
      ],
    },
  ];

  return (
    <SessionContext.Provider value={user}>
      <Layout style={{ minHeight: "100vh" }}>
        <Layout.Sider width={220} theme="light" style={{ borderRight: "1px solid #f0f0f0" }}>
          <Typography.Title level={4} style={{ padding: "16px 20px", margin: 0 }}>
            PDM
          </Typography.Title>
          <Menu mode="inline" selectedKeys={[selected]} items={items} style={{ borderInlineEnd: 0 }} />
        </Layout.Sider>
        <Layout>
          <Layout.Header
            style={{ background: "#fff", padding: "0 24px", display: "flex", justifyContent: "flex-end", borderBottom: "1px solid #f0f0f0" }}
          >
            <Space>
              <NotificationBell onChange={refreshInbox} />
              <span>
                {user.display_name}（{ROLES[user.role]}）
              </span>
              <Button
                icon={<LogoutOutlined />}
                type="text"
                onClick={async () => {
                  await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
                  auth.clear();
                  router.replace("/login");
                }}
              >
                登出
              </Button>
            </Space>
          </Layout.Header>
          <Layout.Content style={{ padding: 24 }}>{children}</Layout.Content>
        </Layout>
      </Layout>
    </SessionContext.Provider>
  );
}

export default function MainLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense>
      <Shell>{children}</Shell>
    </Suspense>
  );
}
