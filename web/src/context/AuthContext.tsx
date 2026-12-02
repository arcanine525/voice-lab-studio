import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { api, getStoredToken, setStoredToken } from "../lib/api";
import type { User } from "../lib/types";

interface AuthContextValue {
  user: User | null;
  pendingUsersCount: number;
  loading: boolean;
  login: (identifier: string, password: string) => Promise<void>;
  logout: () => void;
  refreshMe: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [pendingUsersCount, setPendingUsersCount] = useState(0);
  const [loading, setLoading] = useState(true);

  const refreshMe = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setPendingUsersCount(0);
      setLoading(false);
      return;
    }
    try {
      const res = await api.me();
      setUser(res.user);
      setPendingUsersCount(res.pending_users_count);
    } catch {
      setStoredToken(null);
      setUser(null);
      setPendingUsersCount(0);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshMe();
  }, [refreshMe]);

  const login = useCallback(async (identifier: string, password: string) => {
    const res = await api.login({ identifier, password });
    setStoredToken(res.access_token);
    setUser(res.user);
    if (res.user.role === "admin") {
      try {
        const me = await api.me();
        setPendingUsersCount(me.pending_users_count);
      } catch {
        // ignore
      }
    }
  }, []);

  const logout = useCallback(() => {
    setStoredToken(null);
    setUser(null);
    setPendingUsersCount(0);
  }, []);

  return (
    <AuthContext.Provider value={{ user, pendingUsersCount, loading, login, logout, refreshMe }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
