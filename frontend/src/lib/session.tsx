"use client";

import { createContext, useContext, useMemo, type ComponentType, type ReactNode } from "react";
import type { ModuleKey, PermLevel, Role, User } from "./api";

/** base_role：原本的角色。頁面所屬模組只能看時，role 會暫時當成檢視者，畫面就不會出現編輯按鈕。 */
export type SessionUser = User & { base_role?: Role };

export const SessionContext = createContext<SessionUser | null>(null);

export function useCurrentUser(): SessionUser {
  const user = useContext(SessionContext);
  if (!user) throw new Error("useCurrentUser must be used inside the main layout");
  return user;
}

const RANK: Record<PermLevel, number> = { view: 1, edit: 2, manage: 3 };

/** P104：職務對某個模組的權限；沒有指定模組（個人功能、系統設定）一律可用。 */
export function can(user: User, module: ModuleKey | undefined, level: PermLevel = "view"): boolean {
  if (!module) return true;
  const have = user.permissions?.[module];
  return !!have && RANK[have] >= RANK[level];
}

/** 在某個模組裡的身分：只能看的模組當成檢視者。 */
export function inModule(user: SessionUser, module: ModuleKey | undefined): SessionUser {
  const base = user.base_role ?? user.role;
  const role: Role = base === "engineer" && !can(user, module, "edit") ? "viewer" : base;
  return role === user.role ? user : { ...user, role, base_role: base };
}

/** module 省略時依目前頁面所屬的模組判斷；頁面裡放別的模組的內容時要指定。 */
export function canEdit(user: SessionUser, module?: ModuleKey) {
  const role = module ? inModule(user, module).role : user.role;
  return role === "admin" || role === "engineer";
}

/** 只在有查看權限時顯示，裡面的編輯按鈕依該模組的權限決定。 */
export function Can({ module, children, fallback = null }: { module: ModuleKey | undefined; children: ReactNode; fallback?: ReactNode }) {
  const user = useCurrentUser();
  const value = useMemo(() => inModule(user, module), [user, module]);
  if (!can(user, module)) return <>{fallback}</>;
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

/** 把會嵌在其他模組頁面裡的卡片包上 Can。平板看圖頁沒有 SessionContext，直接顯示（API 仍會檢查）。 */
export function gated<P extends object>(module: ModuleKey, Inner: ComponentType<P>) {
  return function Gated(props: P) {
    const user = useContext(SessionContext);
    if (!user) return <Inner {...props} />;
    return (
      <Can module={module}>
        <Inner {...props} />
      </Can>
    );
  };
}
