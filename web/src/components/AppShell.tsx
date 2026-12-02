import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import {
  Activity,
  AudioLines,
  FileAudio,
  History,
  KeyRound,
  LogOut,
  Menu,
  Mic,
  Moon,
  Shield,
  Sun,
  Terminal,
  X,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { usePlayer } from "../context/PlayerContext";
import { useTheme } from "../context/ThemeContext";
import { api } from "../lib/api";
import type { WorkerHealth } from "../lib/types";
import { WaveformDock } from "./WaveformDock";

const NAV_ITEMS = [
  { to: "/studio", label: "Tạo giọng nói", icon: AudioLines },
  { to: "/voices", label: "Kho giọng & Clone", icon: Mic },
  { to: "/batch", label: "Batch & Phụ đề SRT", icon: FileAudio },
  { to: "/history", label: "Lịch sử Audio", icon: History },
  { to: "/api-keys", label: "API Keys & MCP", icon: Terminal },
];

const PAGE_TITLES: Record<string, string> = {
  "/studio": "Tạo giọng nói",
  "/voices": "Kho giọng & Clone",
  "/batch": "Batch & Phụ đề SRT",
  "/history": "Lịch sử Audio",
  "/api-keys": "API Keys & MCP",
  "/admin": "Quản trị hệ thống",
};

export function AppShell() {
  const { user, pendingUsersCount, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const { track } = usePlayer();
  const location = useLocation();

  const [mobileOpen, setMobileOpen] = useState(false);
  const [worker, setWorker] = useState<WorkerHealth | null>(null);
  const [pwOpen, setPwOpen] = useState(false);
  const [curPw, setCurPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [pwMsg, setPwMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [pwBusy, setPwBusy] = useState(false);

  useEffect(() => {
    setMobileOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const res = await api.workerHealth();
        if (active) setWorker(res);
      } catch {
        if (active) setWorker({ online: false, url: "", error: "unreachable" });
      }
    };
    void poll();
    const id = window.setInterval(poll, 12000);
    return () => {
      active = false;
      window.clearInterval(id);
    };
  }, []);

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwMsg(null);
    setPwBusy(true);
    try {
      const res = await api.changePassword({ current_password: curPw, new_password: newPw });
      setPwMsg({ kind: "ok", text: res.message });
      setCurPw("");
      setNewPw("");
    } catch (err) {
      setPwMsg({
        kind: "err",
        text: err instanceof Error ? err.message : "Đổi mật khẩu thất bại.",
      });
    } finally {
      setPwBusy(false);
    }
  };

  const title = PAGE_TITLES[location.pathname] ?? "Voice Lab Studio";

  const sidebarContent = (
    <div className="flex h-full flex-col">
      {/* Brand */}
      <div className="flex h-14 items-center justify-between border-b px-4">
        <div className="flex items-center gap-2.5">
          <div
            className="flex h-7 w-7 items-center justify-center rounded-md"
            style={{ backgroundColor: "var(--accent-soft)", color: "var(--accent)" }}
          >
            <AudioLines className="h-4 w-4" />
          </div>
          <span className="text-[14px] font-semibold tracking-tight text-primary">
            Voice Lab Studio
          </span>
        </div>
        <button
          type="button"
          onClick={() => setMobileOpen(false)}
          className="rounded-md p-1 text-muted hover:bg-elevated hover:text-primary lg:hidden"
          aria-label="Đóng menu"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
        {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            className={({ isActive }) =>
              `flex items-center gap-2.5 rounded-md px-3 py-2 text-[13px] font-medium transition-colors ${
                isActive
                  ? "text-primary"
                  : "text-muted hover:bg-elevated hover:text-primary"
              }`
            }
            style={({ isActive }) =>
              isActive ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" } : undefined
            }
          >
            <Icon className="h-4 w-4 shrink-0" />
            <span>{label}</span>
          </NavLink>
        ))}

        {user?.role === "admin" ? (
          <div className="mt-5 border-t pt-4">
            <NavLink
              to="/admin"
              className={({ isActive }) =>
                `flex items-center justify-between rounded-md px-3 py-2 text-[13px] font-medium transition-colors ${
                  isActive
                    ? "text-primary"
                    : "text-muted hover:bg-elevated hover:text-primary"
                }`
              }
              style={({ isActive }) =>
                isActive ? { backgroundColor: "var(--accent-soft)", color: "var(--accent)" } : undefined
              }
            >
              <span className="flex items-center gap-2.5">
                <Shield className="h-4 w-4 shrink-0" />
                Quản trị
              </span>
              {pendingUsersCount > 0 ? (
                <span
                  className="font-mono-num rounded-full px-1.5 py-0.5 text-[11px] font-semibold"
                  style={{ backgroundColor: "var(--warn-soft)", color: "var(--warn)" }}
                  title="Tài khoản chờ duyệt"
                >
                  {pendingUsersCount}
                </span>
              ) : null}
            </NavLink>
          </div>
        ) : null}
      </nav>

      {/* Account footer */}
      <div className="border-t p-3">
        <div className="mb-2.5 flex items-center justify-between gap-2 px-1">
          <div className="min-w-0">
            <div className="truncate text-[13px] font-medium text-primary">
              {user?.display_name}
            </div>
            <div className="truncate text-[11px] text-muted">
              @{user?.username} · {user?.role === "admin" ? "Admin" : "Member"}
            </div>
          </div>
          <button
            type="button"
            onClick={toggleTheme}
            aria-label="Chuyển giao diện sáng/tối"
            title={theme === "dark" ? "Chuyển sang Light mode" : "Chuyển sang Dark mode"}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border text-muted transition-colors hover:bg-elevated hover:text-primary"
          >
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          </button>
        </div>

        <div className="flex gap-1.5">
          <button
            type="button"
            onClick={() => {
              setPwMsg(null);
              setPwOpen(true);
            }}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-xs text-muted transition-colors hover:bg-elevated hover:text-primary"
          >
            <KeyRound className="h-3.5 w-3.5" />
            Đổi MK
          </button>
          <button
            type="button"
            onClick={logout}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md border px-2 py-1.5 text-xs text-muted transition-colors hover:bg-elevated hover:text-primary"
          >
            <LogOut className="h-3.5 w-3.5" />
            Đăng xuất
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex h-full bg-canvas text-primary">
      {/* Desktop sidebar */}
      <aside className="hidden w-[236px] shrink-0 border-r bg-surface lg:block">
        {sidebarContent}
      </aside>

      {/* Mobile drawer */}
      {mobileOpen ? (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="w-[256px] border-r bg-surface">{sidebarContent}</div>
          <button
            type="button"
            className="flex-1 bg-black/60"
            onClick={() => setMobileOpen(false)}
            aria-label="Đóng menu"
          />
        </div>
      ) : null}

      {/* Main area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between border-b bg-surface px-4 lg:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-md p-1.5 text-muted hover:bg-elevated hover:text-primary lg:hidden"
              aria-label="Mở menu"
            >
              <Menu className="h-5 w-5" />
            </button>
            <h1 className="text-[15px] font-semibold tracking-tight text-primary">{title}</h1>
          </div>

          {/* Live Worker Status Pill */}
          <div
            className="flex items-center gap-2 rounded-full border px-3 py-1 text-xs"
            style={{
              backgroundColor: worker?.online ? "var(--success-soft)" : "var(--danger-soft)",
              borderColor: "transparent",
              color: worker?.online ? "var(--success)" : "var(--danger)",
            }}
            title={
              worker?.online
                ? `TTS Worker đang hoạt động (${worker.url})`
                : `Không kết nối được TTS Worker (${worker?.error || "offline"})`
            }
          >
            <Activity className="h-3.5 w-3.5 shrink-0" />
            {worker === null ? (
              <span>Đang kiểm tra worker...</span>
            ) : worker.online ? (
              <span className="font-mono-num">
                Worker online · {String(worker.backend || "cpu").toUpperCase()} ·{" "}
                {worker.active ?? 0}/{worker.max_streams ?? 1} stream
                {(worker.waiting ?? 0) > 0 ? ` (${worker.waiting} chờ)` : ""}
              </span>
            ) : (
              <span>Worker offline</span>
            )}
          </div>
        </header>

        <main className={`flex-1 overflow-y-auto px-4 py-6 lg:px-6 ${track ? "pb-28" : "pb-8"}`}>
          <div className="mx-auto max-w-[1320px]">
            <Outlet />
          </div>
        </main>
      </div>

      <WaveformDock />

      {/* Change password dialog */}
      {pwOpen ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div
            className="w-full max-w-sm rounded-lg border bg-surface p-5"
            style={{ boxShadow: "var(--shadow-popover)" }}
          >
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-base font-semibold text-primary">Đổi mật khẩu</h2>
              <button
                type="button"
                onClick={() => setPwOpen(false)}
                className="rounded p-1 text-muted hover:bg-elevated hover:text-primary"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <form onSubmit={handlePasswordChange} className="space-y-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted">
                  Mật khẩu hiện tại
                </label>
                <input
                  type="password"
                  required
                  value={curPw}
                  onChange={(e) => setCurPw(e.target.value)}
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted">
                  Mật khẩu mới (tối thiểu 6 ký tự)
                </label>
                <input
                  type="password"
                  required
                  minLength={6}
                  value={newPw}
                  onChange={(e) => setNewPw(e.target.value)}
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary"
                />
              </div>
              {pwMsg ? (
                <p
                  className="text-xs"
                  style={{ color: pwMsg.kind === "ok" ? "var(--success)" : "var(--danger)" }}
                >
                  {pwMsg.text}
                </p>
              ) : null}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setPwOpen(false)}
                  className="rounded-md border px-3 py-1.5 text-xs font-medium text-muted hover:bg-elevated hover:text-primary"
                >
                  Đóng
                </button>
                <button
                  type="submit"
                  disabled={pwBusy}
                  className="rounded-md px-3.5 py-1.5 text-xs font-medium text-white disabled:opacity-50"
                  style={{ backgroundColor: "var(--accent)" }}
                >
                  {pwBusy ? "Đang lưu..." : "Lưu mật khẩu"}
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}
    </div>
  );
}
