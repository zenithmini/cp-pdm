"use client";

import { DownOutlined, LogoutOutlined, MenuOutlined, UserOutlined } from "@ant-design/icons";
import { Badge, Breadcrumb, Button, ConfigProvider, Dropdown, Grid, Layout, Result, Space, Spin } from "antd";
import Link from "next/link";
import * as shopCache from "@/lib/shopCache";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import FeedbackButton from "@/components/FeedbackButton";
import HelpButton from "@/components/HelpButton";
import MaintenanceBanner, { TrialBanner, useMaintenanceNotice } from "@/components/MaintenanceNotice";
import NotificationBell from "@/components/NotificationBell";
import { api, auth, ROLES, type User } from "@/lib/api";
import { useAiStatus } from "@/lib/ai";
import { can, Can, SessionContext } from "@/lib/session";
import { crumbs, pageModule, visibleGroups, selectedKey } from "@/lib/nav";
import SideNav from "@/components/SideNav";

/** 窄螢幕用手指操作，按鈕與輸入框加高到 40 px。 */
const TOUCH = { token: { controlHeight: 40 } };

// 不能用 undefined：有沒有 theme 會讓 antd 換一層元件，視窗寬度跨過 992 px 時整頁重建，填到一半的內容會不見
const DESKTOP = {};

function Shell({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const [user, setUser] = useState<User | null>(null);
  const [inbox, setInbox] = useState(0);
  const [accountTodo, setAccountTodo] = useState(0); // 管理員：待核准的申請＋申請重設密碼＋待設定職務
  const mustChange = !!user?.must_change_password;
  const needsJob = !!user?.needs_job; // P104：還沒設定職務，只能用我的帳號與說明
  const blocked = mustChange || needsJob;
  const aiStatus = useAiStatus(!!user && !blocked);
  const notice = useMaintenanceNotice(!!user);
  const screens = Grid.useBreakpoint();
  const narrow = screens.lg === false; // 小於 992 px：選單改成抽屜
  const [menuOpen, setMenuOpen] = useState(false);
  useEffect(() => setMenuOpen(false), [pathname, search]);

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
    // 「我的帳號」改完密碼或資料後重新載入
    const reload = () =>
      api<User>("/api/auth/me")
        .then(setUser)
        .catch(() => {});
    window.addEventListener("pdm:user-changed", reload);
    return () => window.removeEventListener("pdm:user-changed", reload);
  }, [router]);

  // 管理員建立或重設密碼後，必須先改密碼
  useEffect(() => {
    if (mustChange && pathname !== "/account") router.replace("/account");
  }, [mustChange, pathname, router]);

  const refreshInbox = useCallback(() => {
    api<{ count: number }>("/api/reviews/inbox/count")
      .then((r) => setInbox(r.count))
      .catch(() => {});
    if (user?.role === "admin")
      api<User[]>("/api/users")
        .then((us) => setAccountTodo(us.filter((u) => u.pending_approval || u.reset_requested_at || (u.is_active && u.needs_job)).length))
        .catch(() => {});
  }, [user?.role]);

  // 換頁或每 60 秒更新待辦數
  useEffect(() => {
    if (!user || blocked) return;
    refreshInbox();
    const t = setInterval(refreshInbox, 60_000);
    window.addEventListener("pdm:inbox-changed", refreshInbox);
    return () => {
      clearInterval(t);
      window.removeEventListener("pdm:inbox-changed", refreshInbox);
    };
  }, [user, blocked, pathname, refreshInbox]);

  if (!user) {
    return (
      <div style={{ minHeight: "100vh", display: "grid", placeItems: "center" }}>
        <Spin size="large" />
      </div>
    );
  }

  const logout = async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    auth.clear();
    await shopCache.clear();
    router.replace("/login");
  };
  const isAdmin = user.role === "admin";
  const aiOn = !!aiStatus && aiStatus.features.ask.mode !== "off";
  const groups = visibleGroups(isAdmin, aiOn, (m) => can(user, m), can(user, "projects", "manage") || !!user.leads_projects);
  const selected = selectedKey(pathname, search);
  const badgeFor = (key: string) => (key === "users" && accountTodo > 0 ? <Badge count={accountTodo} size="small" /> : null);

  return (
    <SessionContext.Provider value={user}>
      <ConfigProvider theme={narrow ? TOUCH : DESKTOP}>
      <Layout hasSider style={{ minHeight: "100vh" }}>
        <SideNav
          userId={user.id}
          groups={groups}
          selected={selected}
          inbox={inbox}
          badgeFor={badgeFor}
          hidden={blocked}
          narrow={narrow}
          open={menuOpen}
          onClose={() => setMenuOpen(false)}
          version={notice?.version}
        />
        <Layout>
          <Layout.Header
            style={{
              position: "sticky",
              top: 0,
              zIndex: 100,
              padding: narrow ? "0 12px" : "0 24px",
              display: "flex",
              gap: 8,
              justifyContent: "space-between",
              alignItems: "center",
              borderBottom: "1px solid #dee2e6",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
              {narrow && !blocked && (
                <Button type="text" icon={<MenuOutlined />} aria-label="開啟選單" onClick={() => setMenuOpen(true)} data-testid="nav-open" />
              )}
              <Breadcrumb
                data-testid="app-breadcrumb"
                style={{ overflow: "hidden", whiteSpace: "nowrap" }}
                items={crumbs(pathname, selected).map((c) => ({ title: c.href ? <Link href={c.href}>{c.label}</Link> : c.label }))}
              />
            </div>
            <Space size={narrow ? 0 : 8}>
              {!mustChange && <HelpButton />}
              {!blocked && <NotificationBell onChange={refreshInbox} />}
              <Dropdown
                trigger={["click"]}
                menu={{
                  items: [
                    { key: "who", type: "group", label: `${user.display_name}（${ROLES[user.role]}）` },
                    { key: "account", icon: <UserOutlined />, label: <Link href="/account">我的帳號</Link> },
                    { type: "divider" },
                    { key: "logout", icon: <LogoutOutlined />, label: <span data-testid="logout">登出</span>, onClick: logout },
                  ],
                }}
              >
                <Button type="text" icon={<UserOutlined />} data-testid="user-menu" aria-label={`使用者選單：${user.display_name}`}>
                  {!narrow && (
                    <>
                      {user.display_name} <DownOutlined style={{ fontSize: 10 }} />
                    </>
                  )}
                </Button>
              </Dropdown>
            </Space>
          </Layout.Header>
          {notice?.trial && <TrialBanner who={`${user.display_name}（${user.jobs.join("、") || ROLES[user.role]}）`} />}
          <MaintenanceBanner data={notice} />
          <Layout.Content style={{ padding: narrow ? "12px 12px 80px" : "24px 24px 80px" }}>
            {mustChange && pathname !== "/account" ? (
              <Spin />
            ) : needsJob && selected !== "account" && selected !== "help" ? (
              <Result
                status="info"
                title="你的帳號還沒有設定職務"
                subTitle="請聯絡管理員設定。設定完成後按「重新整理」，就能使用職務範圍內的功能。"
                data-testid="needs-job"
                extra={[
                  <Button key="r" type="primary" onClick={() => window.dispatchEvent(new Event("pdm:user-changed"))}>
                    重新整理
                  </Button>,
                  <Button key="a" href="/account">
                    我的帳號
                  </Button>,
                ]}
              />
            ) : (
              <Can
                module={pageModule(selected)}
                fallback={
                  <Result
                    status="403"
                    title="沒有權限"
                    subTitle="你的職務沒有這個功能的查看權限，需要使用請聯絡管理員。"
                    data-testid="no-permission"
                    extra={
                      <Button type="primary" href="/home">
                        回首頁
                      </Button>
                    }
                  />
                }
              >
                {children}
              </Can>
            )}
          </Layout.Content>
          {!blocked && <FeedbackButton />}
        </Layout>
      </Layout>
      </ConfigProvider>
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
