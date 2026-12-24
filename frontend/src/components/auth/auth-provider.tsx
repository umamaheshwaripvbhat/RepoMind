"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { useRouter } from "next/navigation";
import {
  ensureCsrfToken,
  fetchMe,
  logoutAllSessions,
  logoutCurrentSession,
} from "@/lib/api";
import type {
  AuthSessionResponse,
  UserProfile,
  WorkspaceSummary,
} from "@/types/auth";

interface AuthContextValue {
  user: UserProfile | null;
  workspaces: WorkspaceSummary[];
  activeWorkspace: WorkspaceSummary | null;
  activeSessionsCount: number;
  loading: boolean;
  setSessionFromAuth: (data: AuthSessionResponse) => void;
  refreshAuth: () => Promise<boolean>;
  selectWorkspace: (workspaceId: string) => void;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<UserProfile | null>(null);
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(
    null
  );
  const [activeSessionsCount, setActiveSessionsCount] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);

  const reconcileActiveWorkspace = useCallback(
    (nextWorkspaces: WorkspaceSummary[]) => {
      setActiveWorkspaceId((current) => {
        if (current && nextWorkspaces.some((w) => w.id === current)) {
          return current;
        }
        return nextWorkspaces[0]?.id ?? null;
      });
    },
    []
  );

  const setSessionFromAuth = useCallback(
    (data: AuthSessionResponse) => {
      setUser(data.user);
      setWorkspaces(data.workspaces);
      setActiveSessionsCount(data.active_sessions_count);
      reconcileActiveWorkspace(data.workspaces);
      setLoading(false);
    },
    [reconcileActiveWorkspace]
  );

  const refreshAuth = useCallback(async (): Promise<boolean> => {
    try {
      const me = await fetchMe();
      setUser(me.user);
      setWorkspaces(me.workspaces);
      setActiveSessionsCount(me.active_sessions_count);
      reconcileActiveWorkspace(me.workspaces);
      return true;
    } catch {
      setUser(null);
      setWorkspaces([]);
      setActiveWorkspaceId(null);
      setActiveSessionsCount(0);
      return false;
    } finally {
      setLoading(false);
    }
  }, [reconcileActiveWorkspace]);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        await ensureCsrfToken();
      } catch {
        // Backend may be offline during initial dev boot
      }
      if (active) {
        await refreshAuth();
      }
    })();
    return () => {
      active = false;
    };
  }, [refreshAuth]);

  useEffect(() => {
    const handleExpired = () => {
      setUser(null);
      setWorkspaces([]);
      setActiveWorkspaceId(null);
      setActiveSessionsCount(0);
      router.push("/login?expired=1");
    };
    window.addEventListener("repomind:session-expired", handleExpired);
    return () => {
      window.removeEventListener("repomind:session-expired", handleExpired);
    };
  }, [router]);

  const selectWorkspace = useCallback(
    (workspaceId: string) => {
      if (workspaces.some((w) => w.id === workspaceId)) {
        setActiveWorkspaceId(workspaceId);
      }
    },
    [workspaces]
  );

  const logout = useCallback(async () => {
    try {
      await logoutCurrentSession();
    } finally {
      setUser(null);
      setWorkspaces([]);
      setActiveWorkspaceId(null);
      setActiveSessionsCount(0);
      router.push("/login");
    }
  }, [router]);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllSessions();
    } finally {
      setUser(null);
      setWorkspaces([]);
      setActiveWorkspaceId(null);
      setActiveSessionsCount(0);
      router.push("/login");
    }
  }, [router]);

  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === activeWorkspaceId) ?? workspaces[0] ?? null,
    [workspaces, activeWorkspaceId]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      workspaces,
      activeWorkspace,
      activeSessionsCount,
      loading,
      setSessionFromAuth,
      refreshAuth,
      selectWorkspace,
      logout,
      logoutAll,
    }),
    [
      user,
      workspaces,
      activeWorkspace,
      activeSessionsCount,
      loading,
      setSessionFromAuth,
      refreshAuth,
      selectWorkspace,
      logout,
      logoutAll,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return ctx;
}
