"use client";

import { FileSearchOutlined, HomeOutlined, InboxOutlined, MenuFoldOutlined, MenuUnfoldOutlined, QuestionCircleOutlined, ReadOutlined, SearchOutlined, StarFilled, StarOutlined } from "@ant-design/icons";
import { App, Badge, Button, Drawer, Input, Layout, Menu, Space, Tooltip } from "antd";
import type { MenuProps } from "antd";
import Link from "next/link";
import { useRouter } from "next/navigation";
import BrandLogo from "@/components/BrandLogo";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { can, useCurrentUser } from "@/lib/session";
import { findItem, groupOf, MAX_PINS, searchNav, type NavGroup, type NavItem } from "@/lib/nav";

type MenuItem = Required<MenuProps>["items"][number];

const CSS = `
.pdm-nav .nav-pin { position: relative; z-index: 2; opacity: 0; margin-left: 6px; color: rgba(255,255,255,.65); transition: opacity .15s; }
.pdm-nav .ant-menu-item:hover .nav-pin, .pdm-nav .nav-pin.on { opacity: 1; }
.pdm-nav .nav-pin.on { color: #faad14; }
.pdm-nav .nav-row { display: flex; align-items: center; justify-content: space-between; gap: 4px; }
.pdm-nav .nav-row > a { flex: 1; overflow: hidden; text-overflow: ellipsis; }
.pdm-nav .ant-menu-inline-collapsed .nav-pin { display: none; }
.pdm-nav .ant-menu-item-selected { box-shadow: inset 4px 0 0 var(--cp-orange); }
.pdm-nav .ant-menu-submenu-selected > .ant-menu-submenu-title .ant-menu-item-icon { color: var(--cp-orange); }
.pdm-nav .nav-muted { color: rgba(255,255,255,.65); font-size: 12px; }
.pdm-nav .nav-tool.ant-btn { color: #fff; }
.pdm-nav .nav-tool.ant-btn:hover { color: #fff; background: #3b4047; }
.pdm-nav .nav-scroll { flex: 1; overflow-y: auto; overflow-x: hidden; scrollbar-width: thin; scrollbar-color: #5a6068 transparent; }
`;

function load<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v ? (JSON.parse(v) as T) : fallback;
  } catch {
    return fallback;
  }
}

function save(key: string, v: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* 無痕模式等情況不存 */
  }
}

/** 左側選單（P82）：功能分類子選單、搜尋、常用釘選、整個收合。 */
export default function SideNav({
  userId,
  groups,
  selected,
  inbox,
  badgeFor,
  hidden,
  narrow,
  open,
  onClose,
  version,
}: {
  userId: number;
  groups: NavGroup[];
  selected: string;
  inbox: number;
  badgeFor: (key: string) => React.ReactNode;
  hidden: boolean;
  narrow: boolean; // 窄螢幕：改用抽屜顯示
  open: boolean;
  onClose: () => void;
  version?: string;
}) {
  const { message } = App.useApp();
  const router = useRouter();
  const user = useCurrentUser();
  const knowledge = can(user, "design");
  const openKey = `pdm:nav:open:${userId}`;
  const [folded, setCollapsed] = useState(false);
  const collapsed = folded && !narrow;
  const [openKeys, setOpenKeys] = useState<string[]>([]);
  const [ready, setReady] = useState(false);
  const [pins, setPins] = useState<string[]>([]);
  const [q, setQ] = useState("");
  const searchRef = useRef<HTMLInputElement | null>(null);

  // 讀取記住的收合與展開狀態
  useEffect(() => {
    setCollapsed(load("pdm:nav:collapsed", false));
    setOpenKeys(load<string[]>(openKey, []));
    setReady(true);
    api<{ pins: string[] }>("/api/auth/me/nav")
      .then((r) => setPins(r.pins))
      .catch(() => setPins([]));
  }, [openKey]);

  // 換頁時展開目前頁面所在的類別
  useEffect(() => {
    if (!ready) return;
    const g = groupOf(selected);
    if (g)
      setOpenKeys((ks) => {
        if (ks.includes(g)) return ks;
        const next = [...ks, g];
        save(openKey, next);
        return next;
      });
  }, [selected, ready, openKey]);

  const visible = useMemo(() => new Set(groups.flatMap((g) => g.items.map((i) => i.key))), [groups]);
  const pinned = pins.filter((k) => visible.has(k)).map((k) => findItem(k)!).filter(Boolean);

  const togglePin = (key: string) => {
    const next = pins.includes(key) ? pins.filter((k) => k !== key) : [...pins, key];
    if (next.length > MAX_PINS) {
      message.warning(`常用功能最多釘選 ${MAX_PINS} 項`);
      return;
    }
    const prev = pins;
    setPins(next);
    api<{ pins: string[] }>("/api/auth/me/nav", { method: "PUT", json: { pins: next } })
      .then((r) => setPins(r.pins))
      .catch((e) => {
        setPins(prev);
        message.error((e as Error).message);
      });
  };

  const row = (i: NavItem, extra?: React.ReactNode): React.ReactNode => {
    const on = pins.includes(i.key);
    return (
      <span className="nav-row">
        <Link href={i.href}>
          <Space size={6}>
            {i.label}
            {badgeFor(i.key)}
            {extra}
          </Space>
        </Link>
        <Tooltip title={on ? "取消釘選" : "釘選到常用"} placement="right">
          <span
            role="button"
            className={`nav-pin${on ? " on" : ""}`}
            data-testid={`nav-pin-${i.key}`}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              togglePin(i.key);
            }}
          >
            {on ? <StarFilled /> : <StarOutlined />}
          </span>
        </Tooltip>
      </span>
    );
  };

  const head: MenuItem[] = [
    { key: "home", icon: <HomeOutlined />, label: <Link href="/home">首頁</Link> },
    ...(can(user, "release")
      ? [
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
        ]
      : []),
  ];
  const help: MenuItem = { key: "help", icon: <QuestionCircleOutlined />, label: <Link href="/help">說明中心</Link> };
  const training: MenuItem = { key: "training", icon: <ReadOutlined />, label: <Link href="/training" data-testid="nav-training">新人訓練</Link> };

  const results = searchNav(groups, q);
  let items: MenuItem[];
  if (q.trim() && !collapsed) {
    items = results.length
      ? results.map((i) => ({
          key: `s:${i.key}`,
          icon: i.icon,
          label: row(i, <span className="nav-muted">{i.group}</span>),
        }))
      : [{ key: "s:none", disabled: true, label: <span className="nav-muted">找不到符合的功能</span> }];
    if (knowledge) items.push({
      key: "s:knowledge-q",
      icon: <FileSearchOutlined />,
      label: (
        <Link href={`/knowledge?q=${encodeURIComponent(q.trim())}`} data-testid="nav-knowledge-search">
          在設計知識中搜尋「{q.trim()}」
        </Link>
      ),
    });
  } else {
    items = [
      ...head,
      ...(pinned.length
        ? [
            {
              type: "group" as const,
              key: "pinned",
              label: <span data-testid="nav-pinned">常用</span>,
              children: pinned.map((i) => ({ key: `pin:${i.key}`, icon: i.icon, label: row(i) })),
            },
          ]
        : []),
      { type: "divider" as const },
      ...groups.map((g) => ({
        key: g.key,
        icon: g.icon,
        label: <span data-testid={`nav-group-${g.key}`}>{g.label}</span>,
        children: g.items.map((i) => ({ key: i.key, icon: i.icon, label: row(i) })),
      })),
      { type: "divider" as const },
      help,
      training,
    ];
  }

  if (hidden) return null;
  const panel = (
    <>
      <style>{CSS}</style>
      <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
        <div style={{ padding: collapsed ? "12px 8px" : "12px 12px 10px 16px", borderBottom: "1px solid #2c3035" }}>
          <div style={{ display: "flex", alignItems: "center", flexDirection: collapsed ? "column" : "row", gap: 8, justifyContent: "space-between" }}>
            <Link href="/home" title="回首頁">
              <BrandLogo variant={collapsed ? "mark" : "full"} height={collapsed ? 30 : 38} />
            </Link>
            {!narrow && (
              <Tooltip title={collapsed ? "展開選單" : "收合選單"} placement="right">
              <Button
                type="text"
                className="nav-tool"
                icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                data-testid="nav-collapse"
                onClick={() => {
                  setCollapsed(!collapsed);
                  save("pdm:nav:collapsed", !collapsed);
                }}
              />
            </Tooltip>
            )}
          </div>
          {!collapsed && (
            <Input
              ref={(el) => {
                searchRef.current = el?.input ?? null;
              }}
              allowClear
              size={narrow ? "middle" : "small"}
              prefix={<SearchOutlined style={{ color: "#bfbfbf" }} />}
              placeholder="搜尋功能，例如：量具"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Escape") setQ("");
                if (e.key === "Enter" && q.trim()) {
                  // 找不到功能時直接帶到設計知識搜尋
                  if (!results[0] && !knowledge) return;
                  router.push(results[0] ? results[0].href : `/knowledge?q=${encodeURIComponent(q.trim())}`);
                  setQ("");
                }
              }}
              style={{ marginTop: 10 }}
              data-testid="nav-search"
            />
          )}
        </div>
        <div className="nav-scroll">
          <Menu
            theme="dark"
            mode="inline"
            inlineIndent={16}
            inlineCollapsed={collapsed}
            selectedKeys={[selected, `pin:${selected}`, `s:${selected}`]}
            openKeys={collapsed ? undefined : openKeys}
            onOpenChange={(ks) => {
              if (collapsed) return;
              setOpenKeys(ks);
              save(openKey, ks);
            }}
            items={items}
            style={{ borderInlineEnd: 0 }}
            onClick={() => {
              if (q) setQ("");
              onClose();
            }}
          />
        </div>
        <div className="nav-muted" style={{ padding: "8px 16px", borderTop: "1px solid #2c3035", textAlign: collapsed ? "center" : "left" }} data-testid="app-version" title="PDM 版本">
          {version ? (collapsed ? version : `PDM ${version}`) : ""}
        </div>
      </div>
    </>
  );
  if (narrow)
    return (
      <Drawer
        placement="left"
        width={280}
        open={open}
        onClose={onClose}
        closable={false}
        className="pdm-nav"
        styles={{ body: { padding: 0, background: "var(--cp-ink)" } }}
        data-testid="side-nav"
      >
        {panel}
      </Drawer>
    );
  return (
    <Layout.Sider
      width={236}
      collapsedWidth={64}
      collapsed={collapsed}
      trigger={null}
      className="pdm-nav"
      style={{ position: "sticky", top: 0, height: "100vh", overflow: "hidden" }}
      data-testid="side-nav"
    >
      {panel}
    </Layout.Sider>
  );
}
