"use client";

import { createContext, useContext } from "react";
import type { User } from "./api";

export const SessionContext = createContext<User | null>(null);

export function useCurrentUser(): User {
  const user = useContext(SessionContext);
  if (!user) throw new Error("useCurrentUser must be used inside the main layout");
  return user;
}

export function canEdit(user: User) {
  return user.role === "admin" || user.role === "engineer";
}
