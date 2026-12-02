import { useState } from "react";
import { Navigate } from "react-router-dom";
import { AlertCircle, AudioLines, CheckCircle2, Loader2, Moon, Sun } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useTheme } from "../context/ThemeContext";
import { api } from "../lib/api";

export function LoginPage() {
  const { user, login } = useAuth();
  const { theme, toggleTheme } = useTheme();

  const [tab, setTab] = useState<"login" | "register">("login");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");

  const [regUsername, setRegUsername] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regName, setRegName] = useState("");
  const [regPassword, setRegPassword] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingNotice, setPendingNotice] = useState<string | null>(null);

  if (user) {
    return <Navigate to="/studio" replace />;
  }

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setPendingNotice(null);
    setBusy(true);
    try {
      await login(identifier.trim(), password);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Đăng nhập thất bại.";
      if (msg.includes("phê duyệt")) {
        setPendingNotice(msg);
      } else {
        setError(msg);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setPendingNotice(null);
    setBusy(true);
    try {
      const res = await api.register({
        username: regUsername.trim(),
        email: regEmail.trim(),
        display_name: regName.trim(),
        password: regPassword,
      });
      setPendingNotice(res.message);
      setRegUsername("");
      setRegEmail("");
      setRegName("");
      setRegPassword("");
      setTab("login");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Đăng ký thất bại.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-full flex-col bg-canvas px-4 py-8">
      <div className="mx-auto flex w-full max-w-md justify-end">
        <button
          type="button"
          onClick={toggleTheme}
          className="flex items-center gap-1.5 rounded-md border bg-surface px-2.5 py-1.5 text-xs text-muted hover:text-primary"
        >
          {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}
          {theme === "dark" ? "Light mode" : "Dark mode"}
        </button>
      </div>

      <div className="mx-auto flex w-full max-w-md flex-1 flex-col justify-center py-6">
        {/* Brand header */}
        <div className="mb-6 flex items-center gap-3">
          <div
            className="flex h-10 w-10 items-center justify-center rounded-lg"
            style={{ backgroundColor: "var(--accent-soft)", color: "var(--accent)" }}
          >
            <AudioLines className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-primary">Voice Lab Studio</h1>
            <p className="text-xs text-muted">
              Tổng hợp giọng nói tiếng Việt 48 kHz &amp; Voice Cloning trên VieNeu-TTS v3 Turbo
            </p>
          </div>
        </div>

        <div className="rounded-lg border bg-surface p-6">
          {/* Mode tabs */}
          <div className="mb-5 grid grid-cols-2 rounded-md bg-elevated p-1">
            <button
              type="button"
              onClick={() => {
                setTab("login");
                setError(null);
              }}
              className="rounded py-1.5 text-xs font-medium transition-colors"
              style={
                tab === "login"
                  ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Đăng nhập
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("register");
                setError(null);
              }}
              className="rounded py-1.5 text-xs font-medium transition-colors"
              style={
                tab === "register"
                  ? { backgroundColor: "var(--bg-surface)", color: "var(--text-primary)" }
                  : { color: "var(--text-muted)" }
              }
            >
              Đăng ký tài khoản
            </button>
          </div>

          {pendingNotice ? (
            <div
              className="mb-4 flex items-start gap-2.5 rounded-md p-3 text-xs"
              style={{ backgroundColor: "var(--warn-soft)", color: "var(--warn)" }}
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              <div>{pendingNotice}</div>
            </div>
          ) : null}

          {error ? (
            <div
              className="mb-4 flex items-start gap-2.5 rounded-md p-3 text-xs"
              style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <div>{error}</div>
            </div>
          ) : null}

          {tab === "login" ? (
            <form onSubmit={handleLogin} className="space-y-4">
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted">
                  Tên đăng nhập hoặc Email
                </label>
                <input
                  type="text"
                  required
                  autoFocus
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  placeholder="admin"
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-xs font-medium text-muted">Mật khẩu</label>
                <input
                  type="password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
                />
              </div>
              <button
                type="submit"
                disabled={busy}
                className="flex w-full items-center justify-center gap-2 rounded-md py-2.5 text-sm font-medium text-white transition-opacity hover:opacity-95 disabled:opacity-50"
                style={{ backgroundColor: "var(--accent)" }}
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                {busy ? "Đang đăng nhập..." : "Đăng nhập vào Studio"}
              </button>
            </form>
          ) : (
            <form onSubmit={handleRegister} className="space-y-3.5">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted">Tên hiển thị</label>
                <input
                  type="text"
                  required
                  value={regName}
                  onChange={(e) => setRegName(e.target.value)}
                  placeholder="Nguyễn Văn A"
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted">Tên đăng nhập</label>
                <input
                  type="text"
                  required
                  minLength={3}
                  value={regUsername}
                  onChange={(e) => setRegUsername(e.target.value)}
                  placeholder="nguyenvana"
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted">Email</label>
                <input
                  type="email"
                  required
                  value={regEmail}
                  onChange={(e) => setRegEmail(e.target.value)}
                  placeholder="a@company.com"
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted">
                  Mật khẩu (tối thiểu 6 ký tự)
                </label>
                <input
                  type="password"
                  required
                  minLength={6}
                  value={regPassword}
                  onChange={(e) => setRegPassword(e.target.value)}
                  placeholder="••••••••"
                  className="w-full rounded-md border bg-elevated px-3 py-2 text-sm text-primary placeholder:text-subtle"
                />
              </div>
              <p className="text-[11px] text-muted">
                Tài khoản mới tạo sẽ ở trạng thái chờ duyệt cho đến khi quản trị viên kích hoạt.
              </p>
              <button
                type="submit"
                disabled={busy}
                className="flex w-full items-center justify-center gap-2 rounded-md py-2.5 text-sm font-medium text-white transition-opacity hover:opacity-95 disabled:opacity-50"
                style={{ backgroundColor: "var(--accent)" }}
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                {busy ? "Đang gửi yêu cầu..." : "Gửi yêu cầu đăng ký"}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
