"use client";

import {
  ContainerOutlined,
  CustomerServiceOutlined,
  TabletOutlined,
  OrderedListOutlined,
  CloudUploadOutlined,
  MessageOutlined,
  QuestionCircleOutlined,
  FlagOutlined,
  BlockOutlined,
  BuildOutlined,
  BugOutlined,
  DollarOutlined,
  NodeIndexOutlined,
  FileProtectOutlined,
  RadarChartOutlined,
  SafetyCertificateOutlined,
  ApiOutlined,
  AppstoreOutlined,
  ShoppingCartOutlined,
  CalculatorOutlined,
  ExperimentOutlined,
  BarcodeOutlined,
  AimOutlined,
  FieldTimeOutlined,
  AlertOutlined,
  AuditOutlined,
  CarryOutOutlined,
  BarChartOutlined,
  BookOutlined,
  BulbOutlined,
  CheckSquareOutlined,
  ClusterOutlined,
  CloudServerOutlined,
  DashboardOutlined,
  LineChartOutlined,
  ProfileOutlined,
  DiffOutlined,
  InboxOutlined,
  PartitionOutlined,
  RobotOutlined,
  SettingOutlined,
  FileDoneOutlined,
  FileSearchOutlined,
  FolderOutlined,
  FormOutlined,
  HomeOutlined,
  NumberOutlined,
  LockOutlined,
  LogoutOutlined,
  ShopOutlined,
  TagsOutlined,
  TeamOutlined,
  UserOutlined,
  UserSwitchOutlined,
  SendOutlined,
  NotificationOutlined,
  RocketOutlined,
  ScheduleOutlined,
  CopyOutlined,
  CommentOutlined,
  SafetyOutlined,
  ColumnWidthOutlined,
  StarOutlined,
  ToolOutlined,
  WarningOutlined,
} from "@ant-design/icons";
import { Badge, Button, Layout, Menu, Space, Spin, Typography } from "antd";
import Link from "next/link";
import * as shopCache from "@/lib/shopCache";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import FeedbackButton from "@/components/FeedbackButton";
import HelpButton from "@/components/HelpButton";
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
  const [accountTodo, setAccountTodo] = useState(0); // 管理員：待核准的申請＋申請重設密碼
  const mustChange = !!user?.must_change_password;
  const aiStatus = useAiStatus(!!user && !mustChange);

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
        .then((us) => setAccountTodo(us.filter((u) => u.pending_approval || u.reset_requested_at).length))
        .catch(() => {});
  }, [user?.role]);

  // 換頁或每 60 秒更新待辦數
  useEffect(() => {
    if (!user || mustChange) return;
    refreshInbox();
    const t = setInterval(refreshInbox, 60_000);
    window.addEventListener("pdm:inbox-changed", refreshInbox);
    return () => {
      clearInterval(t);
      window.removeEventListener("pdm:inbox-changed", refreshInbox);
    };
  }, [user, mustChange, pathname, refreshInbox]);

  if (!user) {
    return (
      <div style={{ minHeight: "100vh", display: "grid", placeItems: "center" }}>
        <Spin size="large" />
      </div>
    );
  }

  const sections = [
    "home",
    "reports",
    "ai-settings",
    "watermark",
    "ai",
    "standards",
    "forms",
    "periodic-review",
    "parts",
    "materials",
    "vendors",
    "part-classes",
    "std-parts",
    "projects",
    "users",
    "reviews",
    "changes",
    "numbers",
    "transmittals",
    "field-reports",
    "assembly",
    "ship-packages",
    "service",
    "quality",
    "gauges",
    "spc",
    "control-plans",
    "submittals",
    "paper-copies",
    "lessons",
    "calcs",
    "design-reviews",
    "gates",
    "inspections",
    "tolerance-stacks",
    "fmeas",
    "requirements",
    "timesheets",
    "reuse",
    "part-search",
    "drawing-standards",
    "prototypes",
    "estimates",
    "dfm",
    "mech-calc",
    "work-centers",
    "item-families",
    "machines",
    "eol",
    "spare-quotes",
    "self-checks",
    "delegations",
    "groups",
    "workflows",
    "audit",
    "api-keys",
    "cad-worker",
    "system",
    "go-live",
    "imports",
    "access-review",
    "maintenance",
    "rollout",
    "feedback",
    "help",
    "account",
  ];
  const selected =
    pathname === "/documents" && search.get("mine") === "1"
      ? "mine"
      : pathname === "/reviews" && search.get("tab") === "inbox"
        ? "inbox"
        : (sections.find((s) => pathname.startsWith(`/${s}`)) ?? "documents");

  const items = [
    {
      key: "home",
      icon: <HomeOutlined />,
      label: <Link href="/home">首頁</Link>,
    },
    {
      key: "help",
      icon: <QuestionCircleOutlined />,
      label: <Link href="/help">說明中心</Link>,
    },
    {
      type: "group" as const,
      label: "文件",
      children: [
        {
          key: "documents",
          icon: <FileSearchOutlined />,
          label: <Link href="/documents">文件庫</Link>,
        },
        {
          key: "mine",
          icon: <LockOutlined />,
          label: <Link href="/documents?mine=1">我簽出的文件</Link>,
        },
        {
          key: "numbers",
          icon: <NumberOutlined />,
          label: <Link href="/numbers">圖號申請</Link>,
        },
        {
          key: "standards",
          icon: <BookOutlined />,
          label: <Link href="/standards">設計規範</Link>,
        },
        {
          key: "lessons",
          icon: <BulbOutlined />,
          label: <Link href="/lessons">設計經驗</Link>,
        },
        {
          key: "calcs",
          icon: <CalculatorOutlined />,
          label: <Link href="/calcs">計算書</Link>,
        },
        {
          key: "tolerance-stacks",
          icon: <ColumnWidthOutlined />,
          label: <Link href="/tolerance-stacks">公差分析</Link>,
        },
        {
          key: "fmeas",
          icon: <AlertOutlined />,
          label: <Link href="/fmeas">DFMEA</Link>,
        },
        {
          key: "requirements",
          icon: <AimOutlined />,
          label: <Link href="/requirements">需求追溯</Link>,
        },
        {
          key: "forms",
          icon: <FormOutlined />,
          label: <Link href="/forms">表單範本</Link>,
        },
        {
          key: "periodic-review",
          icon: <ScheduleOutlined />,
          label: <Link href="/periodic-review">定期複審</Link>,
        },
        ...(aiStatus && aiStatus.features.ask.mode !== "off"
          ? [
              {
                key: "ai",
                icon: <RobotOutlined />,
                label: <Link href="/ai">AI 助理</Link>,
              },
            ]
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
        {
          key: "reviews",
          icon: <CheckSquareOutlined />,
          label: <Link href="/reviews">審核單</Link>,
        },
        {
          key: "self-checks",
          icon: <CarryOutOutlined />,
          label: <Link href="/self-checks">自檢</Link>,
        },
        {
          key: "drawing-standards",
          icon: <FileProtectOutlined />,
          label: <Link href="/drawing-standards">圖面標註規範</Link>,
        },
        {
          key: "changes",
          icon: <DiffOutlined />,
          label: <Link href="/changes">變更管理 ECR/ECN</Link>,
        },
        {
          key: "design-reviews",
          icon: <CommentOutlined />,
          label: <Link href="/design-reviews">設計審查</Link>,
        },
        {
          key: "gates",
          icon: <FlagOutlined />,
          label: <Link href="/gates">設計階段閘門</Link>,
        },
        {
          key: "prototypes",
          icon: <BugOutlined />,
          label: <Link href="/prototypes">試作問題</Link>,
        },
        {
          key: "feedback",
          icon: <MessageOutlined />,
          label: <Link href="/feedback">意見回報</Link>,
        },
        {
          key: "estimates",
          icon: <DollarOutlined />,
          label: <Link href="/estimates">成本估算</Link>,
        },
        {
          key: "dfm",
          icon: <BuildOutlined />,
          label: <Link href="/dfm">DFM／DFA</Link>,
        },
        {
          key: "mech-calc",
          icon: <CalculatorOutlined />,
          label: <Link href="/mech-calc">機構計算</Link>,
        },
        {
          key: "inspections",
          icon: <SafetyOutlined />,
          label: <Link href="/inspections">首件檢驗</Link>,
        },
        {
          key: "transmittals",
          icon: <SendOutlined />,
          label: <Link href="/transmittals">發圖單</Link>,
        },
        {
          key: "submittals",
          icon: <FileDoneOutlined />,
          label: <Link href="/submittals">廠商送審</Link>,
        },
        {
          key: "paper-copies",
          icon: <CopyOutlined />,
          label: <Link href="/paper-copies">紙本圖</Link>,
        },
        {
          key: "field-reports",
          icon: <NotificationOutlined />,
          label: <Link href="/field-reports">現場回報</Link>,
        },
        {
          key: "shop",
          icon: <TabletOutlined />,
          label: <Link href="/shop">現場平板看圖</Link>,
        },
        {
          key: "assembly",
          icon: <OrderedListOutlined />,
          label: <Link href="/assembly">作業指導書／組裝紀錄</Link>,
        },
        {
          key: "ship-packages",
          icon: <ContainerOutlined />,
          label: <Link href="/ship-packages">出貨文件包</Link>,
        },
        {
          key: "service",
          icon: <CustomerServiceOutlined />,
          label: <Link href="/service">服務工單</Link>,
        },
        {
          key: "quality",
          icon: <SafetyCertificateOutlined />,
          label: <Link href="/quality">品質異常與 8D</Link>,
        },
        {
          key: "gauges",
          icon: <DashboardOutlined />,
          label: <Link href="/gauges">量具與治具</Link>,
        },
        {
          key: "spc",
          icon: <LineChartOutlined />,
          label: <Link href="/spc">量測統計 SPC</Link>,
        },
        {
          key: "control-plans",
          icon: <ProfileOutlined />,
          label: <Link href="/control-plans">管制計畫</Link>,
        },
        {
          key: "timesheets",
          icon: <FieldTimeOutlined />,
          label: <Link href="/timesheets">設計工時</Link>,
        },
        {
          key: "reports",
          icon: <BarChartOutlined />,
          label: <Link href="/reports">報表</Link>,
        },
        {
          key: "delegations",
          icon: <UserSwitchOutlined />,
          label: <Link href="/delegations">代理人設定</Link>,
        },
      ],
    },
    {
      type: "group" as const,
      label: "料件",
      children: [
        {
          key: "items",
          icon: <BarcodeOutlined />,
          label: <Link href="/items">料號主檔</Link>,
        },
        {
          key: "reuse",
          icon: <StarOutlined />,
          label: <Link href="/reuse">共用件</Link>,
        },
        {
          key: "part-search",
          icon: <RadarChartOutlined />,
          label: <Link href="/part-search">相似件搜尋</Link>,
        },
        {
          key: "item-families",
          icon: <BlockOutlined />,
          label: <Link href="/item-families">零件族</Link>,
        },
        {
          key: "machines",
          icon: <ToolOutlined />,
          label: <Link href="/machines">出貨機台</Link>,
        },
        {
          key: "materials",
          icon: <ExperimentOutlined />,
          label: <Link href="/materials">材料與處理</Link>,
        },
        {
          key: "work-centers",
          icon: <NodeIndexOutlined />,
          label: <Link href="/work-centers">工作中心與匯率</Link>,
        },
        {
          key: "parts",
          icon: <AppstoreOutlined />,
          label: <Link href="/parts">外購件庫</Link>,
        },
        {
          key: "eol",
          icon: <WarningOutlined />,
          label: <Link href="/eol">停產管理</Link>,
        },
        {
          key: "spare-quotes",
          icon: <ShoppingCartOutlined />,
          label: <Link href="/spare-quotes">備品報價</Link>,
        },
        {
          key: "vendors",
          icon: <ShopOutlined />,
          label: <Link href="/vendors">供應商</Link>,
        },
        {
          key: "std-parts",
          icon: <SafetyCertificateOutlined />,
          label: <Link href="/std-parts">標準件規格化</Link>,
        },
        ...(user.role === "admin"
          ? [
              {
                key: "part-classes",
                icon: <TagsOutlined />,
                label: <Link href="/part-classes">外購件分類</Link>,
              },
            ]
          : []),
      ],
    },
    {
      type: "group" as const,
      label: "設定",
      children: [
        {
          key: "projects",
          icon: <FolderOutlined />,
          label: <Link href="/projects">專案與分類</Link>,
        },
        ...(user.role === "admin"
          ? [
              {
                key: "users",
                icon: <TeamOutlined />,
                label: (
                  <Link href="/users">
                    <Space>
                      使用者管理
                      {accountTodo > 0 && <Badge count={accountTodo} size="small" />}
                    </Space>
                  </Link>
                ),
              },
              {
                key: "groups",
                icon: <ClusterOutlined />,
                label: <Link href="/groups">群組／職務</Link>,
              },
              {
                key: "workflows",
                icon: <PartitionOutlined />,
                label: <Link href="/workflows">審核流程</Link>,
              },
              {
                key: "access-review",
                icon: <SafetyOutlined />,
                label: <Link href="/access-review">帳號權限檢查</Link>,
              },
              {
                key: "audit",
                icon: <AuditOutlined />,
                label: <Link href="/audit">稽核紀錄</Link>,
              },
              {
                key: "api-keys",
                icon: <ApiOutlined />,
                label: <Link href="/api-keys">API 金鑰</Link>,
              },
              {
                key: "cad-worker",
                icon: <CloudServerOutlined />,
                label: <Link href="/cad-worker">CAD Worker</Link>,
              },
              {
                key: "system",
                icon: <DashboardOutlined />,
                label: <Link href="/system">系統狀態</Link>,
              },
              {
                key: "go-live",
                icon: <FlagOutlined />,
                label: <Link href="/go-live">上線驗收</Link>,
              },
              {
                key: "rollout",
                icon: <RocketOutlined />,
                label: <Link href="/rollout">全面上線</Link>,
              },
              {
                key: "maintenance",
                icon: <ScheduleOutlined />,
                label: <Link href="/maintenance">例行維護</Link>,
              },
              {
                key: "imports",
                icon: <CloudUploadOutlined />,
                label: <Link href="/imports">舊圖匯入</Link>,
              },
              {
                key: "ai-settings",
                icon: <SettingOutlined />,
                label: <Link href="/ai-settings">AI 設定</Link>,
              },
              {
                key: "watermark",
                icon: <SafetyCertificateOutlined />,
                label: <Link href="/watermark">浮水印與核准章</Link>,
              },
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
          {!mustChange && <Menu mode="inline" selectedKeys={[selected]} items={items} style={{ borderInlineEnd: 0 }} />}
        </Layout.Sider>
        <Layout>
          <Layout.Header
            style={{
              background: "#fff",
              padding: "0 24px",
              display: "flex",
              justifyContent: "flex-end",
              borderBottom: "1px solid #f0f0f0",
            }}
          >
            <Space>
              {!mustChange && <HelpButton />}
              {!mustChange && <NotificationBell onChange={refreshInbox} />}
              <Link href="/account" title="我的帳號：改密碼、Email">
                <UserOutlined /> {user.display_name}（{ROLES[user.role]}）
              </Link>
              <Button
                icon={<LogoutOutlined />}
                type="text"
                onClick={async () => {
                  await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
                  auth.clear();
                  await shopCache.clear();
                  router.replace("/login");
                }}
              >
                登出
              </Button>
            </Space>
          </Layout.Header>
          <Layout.Content style={{ padding: "24px 24px 80px" }}>
            {mustChange && pathname !== "/account" ? <Spin /> : children}
          </Layout.Content>
          {!mustChange && <FeedbackButton />}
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
