"use client";

import {
  AppstoreOutlined,
  BookOutlined,
  FileSearchOutlined,
  FolderOutlined,
  FormOutlined,
  LockOutlined,
  LogoutOutlined,
  ShopOutlined,
  TagsOutlined,
  TeamOutlined,
} from "@ant-design/icons";
import { Button, Layout, Menu, Space, Spin, Typography } from "antd";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, auth, ROLES, type User } from "@/lib/api";
import { SessionContext } from "@/lib/session";

function Shell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const [user, setUser] = useState<User | null>(null);

  useEffect(() => {
    if (!auth.token) {
      router.replace("/login");
      return;
    }
    api<User>("/api/auth/me").then(setUser).catch(() => router.replace("/login"));
  }, [router]);

  if (!user) {
    return (
      <div style={{ minHeight: "100vh", display: "grid", placeItems: "center" }}>
        <Spin size="large" />
      </div>
    );
  }

  const sections = ["standards", "forms", "parts", "vendors", "part-classes", "projects", "users"];
  const selected =
    pathname === "/documents" && search.get("mine") === "1"
      ? "mine"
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
          ? [{ key: "users", icon: <TeamOutlined />, label: <Link href="/users">使用者管理</Link> }]
          : []),
      ],
    },
  ];

  return (
    <SessionContext.Provider value={user}>
      <Layout style={{ minHeight: "100vh" }}>
        <Layout.Sider width={210} theme="light" style={{ borderRight: "1px solid #f0f0f0" }}>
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
              <span>
                {user.display_name}（{ROLES[user.role]}）
              </span>
              <Button
                icon={<LogoutOutlined />}
                type="text"
                onClick={() => {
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
