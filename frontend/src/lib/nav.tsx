/**
 * 左側選單定義（P82）：先依功能分類，類別內依 SOP 順序排列。
 * layout 依這裡產生子選單、判斷目前頁面、搜尋與常用釘選。
 */
import {
  AimOutlined,
  CompassOutlined,
  AlertOutlined,
  ApiOutlined,
  AppstoreOutlined,
  AuditOutlined,
  BarChartOutlined,
  BarcodeOutlined,
  BlockOutlined,
  BookOutlined,
  BugOutlined,
  BuildOutlined,
  BulbOutlined,
  CalculatorOutlined,
  CarryOutOutlined,
  CheckSquareOutlined,
  CloudServerOutlined,
  CloudUploadOutlined,
  ClusterOutlined,
  ColumnWidthOutlined,
  CommentOutlined,
  ContainerOutlined,
  CopyOutlined,
  CustomerServiceOutlined,
  DashboardOutlined,
  DiffOutlined,
  DollarOutlined,
  ExperimentOutlined,
  FieldTimeOutlined,
  FileDoneOutlined,
  FileProtectOutlined,
  FileSearchOutlined,
  FlagOutlined,
  FolderOutlined,
  FormOutlined,
  LineChartOutlined,
  LockOutlined,
  MessageOutlined,
  NodeIndexOutlined,
  NotificationOutlined,
  NumberOutlined,
  OrderedListOutlined,
  PartitionOutlined,
  ProfileOutlined,
  RadarChartOutlined,
  RobotOutlined,
  RocketOutlined,
  SafetyCertificateOutlined,
  SafetyOutlined,
  ScheduleOutlined,
  SendOutlined,
  SettingOutlined,
  SolutionOutlined,
  ShopOutlined,
  SlidersOutlined,
  TranslationOutlined,
  ShoppingCartOutlined,
  StarOutlined,
  TabletOutlined,
  TagsOutlined,
  TeamOutlined,
  ToolOutlined,
  WarningOutlined,
  DeploymentUnitOutlined,
  FileTextOutlined,
  AuditOutlined as ReviewIcon,
  SwapOutlined,
  ExperimentFilled,
  CustomerServiceFilled,
  DatabaseOutlined,
  FundOutlined,
  ControlOutlined,
  SyncOutlined,
} from "@ant-design/icons";
import type { ReactNode } from "react";

export interface NavItem {
  key: string;
  href: string;
  label: string;
  icon: ReactNode;
  /** 只有管理員看得到 */
  admin?: boolean;
  /** 需要開啟 AI 問答 */
  ai?: boolean;
  /** 搜尋用的別名 */
  alias?: string;
}

export interface NavGroup {
  key: string;
  label: string;
  icon: ReactNode;
  items: NavItem[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    key: "g-design",
    label: "設計開發",
    icon: <DeploymentUnitOutlined />,
    items: [
      { key: "inquiries", href: "/inquiries", label: "客戶詢價", icon: <SolutionOutlined />, alias: "詢價 報價 客製 規格 業務 評估" },
      { key: "knowledge", href: "/knowledge", label: "設計知識搜尋", icon: <FileSearchOutlined />, alias: "搜尋 經驗 8D 案例 知識 對策" },
      { key: "requirements", href: "/requirements", label: "需求追溯", icon: <AimOutlined />, alias: "規格書 需求" },
      { key: "standards", href: "/standards", label: "設計規範", icon: <BookOutlined />, alias: "規範 型錄" },
      { key: "lessons", href: "/lessons", label: "設計經驗", icon: <BulbOutlined />, alias: "經驗庫" },
      { key: "mech-calc", href: "/mech-calc", label: "機構計算", icon: <CalculatorOutlined />, alias: "齒輪 凸輪 軸承 螺栓 蝸桿 油封" },
      { key: "cam-cases", href: "/cam-cases", label: "凸輪案例庫", icon: <ExperimentOutlined />, alias: "滾齒凸輪 滾子凸輪 案例 相似設計 分割器" },
      { key: "calcs", href: "/calcs", label: "計算書", icon: <CalculatorOutlined /> },
      { key: "tolerance-stacks", href: "/tolerance-stacks", label: "公差分析", icon: <ColumnWidthOutlined />, alias: "公差 尺寸鏈" },
      { key: "fmeas", href: "/fmeas", label: "DFMEA", icon: <AlertOutlined />, alias: "失效模式 FMEA" },
      { key: "dfm", href: "/dfm", label: "DFM／DFA", icon: <BuildOutlined />, alias: "可製造性 組裝性" },
      { key: "estimates", href: "/estimates", label: "成本估算", icon: <DollarOutlined />, alias: "報價 成本" },
      { key: "ai", href: "/ai", label: "AI 助理", icon: <RobotOutlined />, ai: true, alias: "問答" },
    ],
  },
  {
    key: "g-docs",
    label: "圖面與文件",
    icon: <FileTextOutlined />,
    items: [
      { key: "numbers", href: "/numbers", label: "圖號申請", icon: <NumberOutlined />, alias: "編號" },
      { key: "documents", href: "/documents", label: "文件庫", icon: <FileSearchOutlined />, alias: "圖面 3D 2D" },
      { key: "mine", href: "/documents?mine=1", label: "我簽出的文件", icon: <LockOutlined />, alias: "簽出" },
      { key: "drawing-standards", href: "/drawing-standards", label: "圖面標註規範", icon: <FileProtectOutlined />, alias: "標註" },
      { key: "forms", href: "/forms", label: "表單範本", icon: <FormOutlined /> },
      { key: "translations", href: "/translations", label: "多語對照與翻譯", icon: <TranslationOutlined />, alias: "英文 簡體 翻譯 詞庫 English 外銷" },
      { key: "periodic-review", href: "/periodic-review", label: "定期複審", icon: <ScheduleOutlined /> },
    ],
  },
  {
    key: "g-release",
    label: "審核與發行",
    icon: <ReviewIcon />,
    items: [
      { key: "self-checks", href: "/self-checks", label: "自檢", icon: <CarryOutOutlined />, alias: "檢查清單" },
      { key: "reviews", href: "/reviews", label: "審核單", icon: <CheckSquareOutlined />, alias: "送審 會簽 簽核" },
      { key: "design-reviews", href: "/design-reviews", label: "設計審查", icon: <CommentOutlined />, alias: "DR 會議" },
      { key: "gates", href: "/gates", label: "設計階段閘門", icon: <FlagOutlined />, alias: "階段" },
      { key: "transmittals", href: "/transmittals", label: "發圖單", icon: <SendOutlined />, alias: "發圖" },
      { key: "paper-copies", href: "/paper-copies", label: "紙本圖", icon: <CopyOutlined />, alias: "回收 借閱" },
      { key: "submittals", href: "/submittals", label: "廠商送審", icon: <FileDoneOutlined /> },
      { key: "delegations", href: "/delegations", label: "代理人設定", icon: <TeamOutlined />, alias: "請假 代理" },
    ],
  },
  {
    key: "g-change",
    label: "變更管理",
    icon: <SwapOutlined />,
    items: [
      { key: "changes", href: "/changes", label: "變更管理 ECR／ECN", icon: <DiffOutlined />, alias: "ECR ECN 設變 生效" },
      { key: "eol", href: "/eol", label: "停產管理", icon: <WarningOutlined />, alias: "EOL 替代料" },
    ],
  },
  {
    key: "g-quality",
    label: "品質管理",
    icon: <ExperimentFilled />,
    items: [
      { key: "prototypes", href: "/prototypes", label: "試作問題", icon: <BugOutlined />, alias: "樣機" },
      { key: "inspections", href: "/inspections", label: "首件檢驗", icon: <SafetyOutlined />, alias: "進料 檢驗單" },
      { key: "control-plans", href: "/control-plans", label: "管制計畫", icon: <ProfileOutlined />, alias: "Control Plan CC SC 特殊特性" },
      { key: "gauges", href: "/gauges", label: "量具與治具", icon: <DashboardOutlined />, alias: "校正 檢具" },
      { key: "spc", href: "/spc", label: "量測統計 SPC", icon: <LineChartOutlined />, alias: "製程能力 Cpk 管制圖" },
      { key: "precision-tests", href: "/precision-tests", label: "出貨精度檢驗", icon: <CompassOutlined />, alias: "ISO 230-2 定位精度 重複精度 背隙 偏轉 雷射干涉儀" },
      { key: "index-comp", href: "/index-comp", label: "分度補償", icon: <SlidersOutlined />, alias: "螺距補償 背隙補償 pitch error compensation FANUC Siemens Heidenhain 三菱" },
      { key: "quality", href: "/quality", label: "品質異常與 8D", icon: <SafetyCertificateOutlined />, alias: "8D 異常 客訴" },
    ],
  },
  {
    key: "g-shop",
    label: "生產與現場",
    icon: <ControlOutlined />,
    items: [
      { key: "assembly", href: "/assembly", label: "作業指導書／組裝紀錄", icon: <OrderedListOutlined />, alias: "SOP 組裝 出廠檢驗" },
      { key: "preload", href: "/preload", label: "凸輪預壓調整", icon: <ToolOutlined />, alias: "預壓 偏心套 背隙 啟動扭矩 滾齒凸輪 preload" },
      { key: "clamp", href: "/clamp", label: "夾緊與剎車測試", icon: <LockOutlined />, alias: "夾緊 剎車 保持扭矩 滑動扭矩 安全係數 洩漏 clamp brake" },
      { key: "lube", href: "/lube", label: "潤滑與油品", icon: <ExperimentOutlined />, alias: "潤滑 油品 換油 加注 油脂 黏度 清淨度 漏油 lubrication oil grease" },
      { key: "shop", href: "/shop", label: "現場平板看圖", icon: <TabletOutlined />, alias: "平板 QR" },
      { key: "param-templates", href: "/param-templates", label: "控制器參數範本", icon: <SlidersOutlined />, alias: "參數 補償 螺距 背隙 FANUC Siemens Heidenhain 三菱" },
      { key: "machines", href: "/machines", label: "出貨機台", icon: <ToolOutlined />, alias: "序號 機台履歷 參數備份" },
      { key: "ship-packages", href: "/ship-packages", label: "出貨文件包", icon: <ContainerOutlined />, alias: "隨機文件" },
    ],
  },
  {
    key: "g-service",
    label: "售後服務",
    icon: <CustomerServiceFilled />,
    items: [
      { key: "service", href: "/service", label: "服務工單", icon: <CustomerServiceOutlined />, alias: "保固 維修 精度校正" },
      { key: "field-reports", href: "/field-reports", label: "現場回報", icon: <NotificationOutlined /> },
      { key: "spare-quotes", href: "/spare-quotes", label: "備品報價", icon: <ShoppingCartOutlined />, alias: "備品" },
    ],
  },
  {
    key: "g-parts",
    label: "料件與供應商",
    icon: <DatabaseOutlined />,
    items: [
      { key: "items", href: "/items", label: "料號主檔", icon: <BarcodeOutlined />, alias: "料號 ERP" },
      { key: "item-families", href: "/item-families", label: "零件族", icon: <BlockOutlined /> },
      { key: "reuse", href: "/reuse", label: "共用件", icon: <StarOutlined />, alias: "優選" },
      { key: "part-search", href: "/part-search", label: "相似件搜尋", icon: <RadarChartOutlined /> },
      { key: "std-parts", href: "/std-parts", label: "標準件規格化", icon: <SafetyCertificateOutlined /> },
      { key: "parts", href: "/parts", label: "外購件庫", icon: <AppstoreOutlined />, alias: "型錄 軸承 馬達" },
      { key: "part-classes", href: "/part-classes", label: "外購件分類", icon: <TagsOutlined />, admin: true },
      { key: "materials", href: "/materials", label: "材料與處理", icon: <ExperimentOutlined />, alias: "熱處理 表面處理" },
      { key: "vendors", href: "/vendors", label: "供應商", icon: <ShopOutlined />, alias: "廠商" },
    ],
  },
  {
    key: "g-reports",
    label: "報表與管理",
    icon: <FundOutlined />,
    items: [
      { key: "reports", href: "/reports", label: "報表", icon: <BarChartOutlined />, alias: "統計" },
      { key: "timesheets", href: "/timesheets", label: "設計工時", icon: <FieldTimeOutlined />, alias: "工時" },
      { key: "work-centers", href: "/work-centers", label: "工作中心與匯率", icon: <NodeIndexOutlined /> },
      { key: "feedback", href: "/feedback", label: "意見回報", icon: <MessageOutlined /> },
    ],
  },
  {
    key: "g-system",
    label: "系統設定",
    icon: <SettingOutlined />,
    items: [
      { key: "projects", href: "/projects", label: "專案與分類", icon: <FolderOutlined /> },
      { key: "users", href: "/users", label: "使用者管理", icon: <TeamOutlined />, admin: true, alias: "帳號" },
      { key: "groups", href: "/groups", label: "群組／職務", icon: <ClusterOutlined />, admin: true },
      { key: "workflows", href: "/workflows", label: "審核流程", icon: <PartitionOutlined />, admin: true },
      { key: "access-review", href: "/access-review", label: "帳號權限檢查", icon: <SafetyOutlined />, admin: true },
      { key: "audit", href: "/audit", label: "稽核紀錄", icon: <AuditOutlined />, admin: true },
      { key: "api-keys", href: "/api-keys", label: "API 金鑰", icon: <ApiOutlined />, admin: true },
      { key: "cad-worker", href: "/cad-worker", label: "CAD Worker", icon: <CloudServerOutlined />, admin: true },
      { key: "system", href: "/system", label: "系統狀態", icon: <DashboardOutlined />, admin: true, alias: "設定" },
      { key: "go-live", href: "/go-live", label: "上線驗收", icon: <FlagOutlined />, admin: true },
      { key: "rollout", href: "/rollout", label: "全面上線", icon: <RocketOutlined />, admin: true },
      { key: "maintenance", href: "/maintenance", label: "例行維護", icon: <ScheduleOutlined />, admin: true, alias: "備份" },
      { key: "system-update", href: "/system-update", label: "系統更新", icon: <SyncOutlined />, admin: true, alias: "更新 升級 版本 安裝" },
      { key: "imports", href: "/imports", label: "舊圖匯入", icon: <CloudUploadOutlined />, admin: true },
      { key: "ai-settings", href: "/ai-settings", label: "AI 設定", icon: <SettingOutlined />, admin: true },
      { key: "watermark", href: "/watermark", label: "浮水印與核准章", icon: <SafetyCertificateOutlined />, admin: true },
    ],
  },
];

/** 依權限與 AI 開關過濾後的分類。 */
export function visibleGroups(isAdmin: boolean, aiOn: boolean): NavGroup[] {
  return NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => (!i.admin || isAdmin) && (!i.ai || aiOn)) })).filter((g) => g.items.length);
}

/** 不在分類中的頁面（首頁、我的待辦、說明中心、我的帳號）也要能判斷選取。 */
const EXTRA_PREFIXES = ["home", "help", "training", "account"];

/** 依網址判斷目前選取的選單 key。 */
export function selectedKey(pathname: string, search: URLSearchParams): string {
  if (pathname === "/documents" && search.get("mine") === "1") return "mine";
  if (pathname === "/reviews" && search.get("tab") === "inbox") return "inbox";
  for (const p of EXTRA_PREFIXES) if (pathname.startsWith(`/${p}`)) return p;
  let best = "";
  let bestKey = "documents";
  for (const g of NAV_GROUPS)
    for (const i of g.items) {
      const path = i.href.split("?")[0];
      if (i.key === "mine") continue;
      if ((pathname === path || pathname.startsWith(`${path}/`)) && path.length > best.length) {
        best = path;
        bestKey = i.key;
      }
    }
  return bestKey;
}

export function groupOf(key: string): string | undefined {
  return NAV_GROUPS.find((g) => g.items.some((i) => i.key === key))?.key;
}

export function findItem(key: string): (NavItem & { group: string }) | undefined {
  for (const g of NAV_GROUPS) {
    const i = g.items.find((x) => x.key === key);
    if (i) return { ...i, group: g.label };
  }
  return undefined;
}

/** 搜尋：名稱或別名包含關鍵字（不分大小寫）。 */
export function searchNav(groups: NavGroup[], q: string): (NavItem & { group: string })[] {
  const t = q.trim().toLowerCase();
  if (!t) return [];
  const out: (NavItem & { group: string })[] = [];
  for (const g of groups)
    for (const i of g.items) if (`${i.label} ${i.alias ?? ""}`.toLowerCase().includes(t)) out.push({ ...i, group: g.label });
  return out;
}

const EXTRA_LABEL: Record<string, string> = { home: "首頁", inbox: "我的待辦", help: "說明中心", training: "新人訓練", account: "我的帳號" };

/** 頁首的目前位置：類別 › 功能；在明細頁時功能名稱可以點回清單。 */
export function crumbs(pathname: string, key: string): { label: string; href?: string }[] {
  if (EXTRA_LABEL[key]) return [{ label: EXTRA_LABEL[key] }];
  const i = findItem(key);
  if (!i) return [];
  const path = i.href.split("?")[0];
  return pathname === path ? [{ label: i.group }, { label: i.label }] : [{ label: i.group }, { label: i.label, href: i.href }, { label: "明細" }];
}

export const MAX_PINS = 15;
