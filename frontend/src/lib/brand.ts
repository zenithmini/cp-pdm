// P102：康普（CAMPOWER）公司色系，取自官網 CSS 與商標。CSS 裡請用 globals.css 的 --cp-* 變數，兩邊要一致。

import type { ThemeConfig } from "antd";

export const BRAND = {
  orange: "#EB5F09", // 官網主色：目前頁面標示、色條、焦點框（不當白字底色，對比只有 3.4）
  action: "#C94F05", // 主要按鈕（配白字 4.56）
  actionHover: "#BA4B07",
  actionActive: "#A14106",
  link: "#BA4B07", // 連結，白底與淺灰底都清楚
  ink: "#161519", // 選單、頂列、登入頁
  slate: "#2C3035", // 選單子層
  slateHover: "#3B4047",
  mist: "#F3F5F6", // 內容區底色
  head: "#E9EBED", // 表頭
  text: "#212529",
  muted: "#5C636A", // 次要文字，淺灰底上仍有 4.5 以上
} as const;

export const HEADER_H = 56;

export const brandTheme: ThemeConfig = {
  token: {
    colorPrimary: BRAND.action,
    colorPrimaryHover: BRAND.actionHover,
    colorPrimaryActive: BRAND.actionActive,
    colorLink: BRAND.link,
    colorLinkHover: BRAND.action,
    colorLinkActive: BRAND.actionActive,
    colorBgLayout: BRAND.mist,
    colorTextBase: BRAND.text,
    colorTextDescription: BRAND.muted, // 次要說明、欄位名稱
    borderRadius: 6,
  },
  components: {
    Layout: { siderBg: BRAND.ink, headerBg: "#fff", headerHeight: HEADER_H, bodyBg: BRAND.mist },
    Menu: {
      darkItemBg: BRAND.ink,
      darkSubMenuItemBg: BRAND.slate,
      darkPopupBg: BRAND.slate,
      darkItemColor: "rgba(255,255,255,0.85)",
      darkItemHoverBg: BRAND.slateHover,
      darkItemSelectedBg: "#4A2A17",
      darkItemSelectedColor: "#fff",
      darkGroupTitleColor: "rgba(255,255,255,0.65)",
    },
    Table: { headerBg: BRAND.head, headerColor: BRAND.text, headerSplitColor: "#D5D9DD", rowHoverBg: "#FDF4EE" },
    Card: { headerFontSize: 16, headerFontSizeSM: 14 },
    Form: { itemMarginBottom: 20, labelColor: "#495057" },
    Breadcrumb: { itemColor: BRAND.muted, linkColor: BRAND.muted, separatorColor: BRAND.muted, lastItemColor: BRAND.text },
    Descriptions: { labelColor: BRAND.muted },
    Tabs: { itemSelectedColor: BRAND.link, inkBarColor: BRAND.orange },
  },
};
