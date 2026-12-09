import { useState, type FormEvent } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import { AlertTriangle, Eye, EyeOff, Lock, LogIn, Mail } from 'lucide-react';
import { inspectPasswordInput } from '../utils/passwordCheck';

interface LoginScreenProps {
  client: SupabaseClient;
  brandName?: string;
  initialError?: string | null;
}

function formatSignInError(rawMessage: string): string {
  const lower = rawMessage.toLowerCase();
  if (lower.includes('invalid login credentials')) {
    return 'Sai email hoặc mật khẩu. Hãy bấm biểu tượng con mắt để kiểm tra mật khẩu thực tế (tránh Unikey gõ dấu hoặc trình duyệt tự điền mật khẩu cũ), hoặc dùng nút "Quên mật khẩu" bên dưới.';
  }
  if (lower.includes('email not confirmed')) {
    return 'Email tài khoản chưa được xác thực trên Supabase Auth.';
  }
  if (lower.includes('rate limit') || lower.includes('too many requests')) {
    return 'Thử đăng nhập quá nhiều lần liên tiếp. Vui lòng đợi khoảng 60 giây rồi thử lại.';
  }
  return `Đăng nhập thất bại: ${rawMessage}`;
}

export function LoginScreen({
  client,
  brandName = 'Economic Wire AI',
  initialError = null,
}: LoginScreenProps) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [sendingReset, setSendingReset] = useState(false);
  const [error, setError] = useState<string | null>(initialError);
  const [recoveryNotice, setRecoveryNotice] = useState<string | null>(null);

  const pwInspect = inspectPasswordInput(password);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const normalizedEmail = email.trim().toLowerCase();
    if (!normalizedEmail || !password) {
      setError('Vui lòng nhập đầy đủ Email và Mật khẩu.');
      return;
    }

    setSubmitting(true);
    setError(null);
    setRecoveryNotice(null);

    let { error: authError } = await client.auth.signInWithPassword({
      email: normalizedEmail,
      password,
    });

    if (authError && password !== password.trim() && password.trim().length > 0) {
      const retry = await client.auth.signInWithPassword({
        email: normalizedEmail,
        password: password.trim(),
      });
      authError = retry.error;
    }

    if (authError) {
      setError(formatSignInError(authError.message));
    }
    setSubmitting(false);
  };

  const handleForgotPassword = async () => {
    const normalizedEmail = email.trim().toLowerCase();
    if (!normalizedEmail || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(normalizedEmail)) {
      setError('Vui lòng nhập đúng Email quản trị ở ô phía trên trước khi gửi link đặt lại mật khẩu.');
      return;
    }
    if (typeof client.auth.resetPasswordForEmail !== 'function') {
      setError('Trình xác thực hiện không hỗ trợ gửi email đặt lại mật khẩu.');
      return;
    }

    setSendingReset(true);
    setError(null);
    setRecoveryNotice(null);
    try {
      const redirectTo =
        typeof window !== 'undefined'
          ? `${window.location.origin}${window.location.pathname}`
          : undefined;
      const { error: resetErr } = await client.auth.resetPasswordForEmail(
        normalizedEmail,
        redirectTo ? { redirectTo } : undefined,
      );
      if (resetErr) {
        setError(`Không gửi được email đặt lại mật khẩu: ${resetErr.message}`);
        return;
      }
      setRecoveryNotice(
        `Đã gửi link khôi phục mật khẩu tới ${normalizedEmail}. Hãy mở hộp thư đến (hoặc Spam) và bấm vào link trong email để đặt mật khẩu mới.`,
      );
    } finally {
      setSendingReset(false);
    }
  };

  return (
    <main
      style={{
        minHeight: '100dvh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 16,
      }}
    >
      <section className="card" style={{ maxWidth: 440, width: '100%' }}>
        <form className="stack" onSubmit={(e) => void handleSubmit(e)}>
          <div className="row">
            <div className="brand-mark">EW</div>
            <div>
              <h1 className="page-title">{brandName}</h1>
              <p className="page-subtitle">Đăng nhập quản trị viên (Supabase Auth)</p>
            </div>
          </div>

          {error && (
            <div className="banner banner-error" role="alert">
              {error}
            </div>
          )}

          {recoveryNotice && (
            <div className="banner banner-info" role="status">
              {recoveryNotice}
            </div>
          )}

          <div className="field">
            <label className="field-label" htmlFor="login-email">
              Email quản trị
            </label>
            <input
              id="login-email"
              type="email"
              className="input"
              autoComplete="email"
              spellCheck={false}
              autoCapitalize="none"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="admin@example.com"
              required
            />
          </div>

          <div className="field">
            <div className="row-between">
              <label className="field-label" htmlFor="login-password">
                Mật khẩu
              </label>
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
                style={{
                  background: 'none',
                  border: 'none',
                  color: 'var(--accent-cyan)',
                  cursor: 'pointer',
                  fontSize: 12,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: 0,
                }}
              >
                {showPassword ? <EyeOff size={14} /> : <Eye size={14} />}
                {showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'}
              </button>
            </div>
            <input
              id="login-password"
              type={showPassword ? 'text' : 'password'}
              className="input"
              autoComplete="current-password"
              spellCheck={false}
              autoCapitalize="none"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              required
            />
          </div>

          {(pwInspect.hasVietnameseDiacritics || pwInspect.hasOuterWhitespace) && (
            <div className="banner banner-warning" role="status">
              <div className="row" style={{ gap: 8, alignItems: 'flex-start' }}>
                <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                <span>
                  {pwInspect.hasVietnameseDiacritics
                    ? 'Đang có chữ Tiếng Việt có dấu trong ô mật khẩu (Unikey đang bật). Bấm "Hiện mật khẩu" để kiểm tra ký tự thực tế.'
                    : 'Mật khẩu đang có khoảng trắng ở đầu hoặc cuối.'}
                </span>
              </div>
            </div>
          )}

          <button type="submit" className="btn btn-primary btn-full" disabled={submitting}>
            <LogIn size={18} />
            {submitting ? 'Đang đăng nhập...' : 'Đăng nhập'}
          </button>

          <button
            type="button"
            className="btn btn-secondary btn-full"
            disabled={sendingReset || submitting}
            onClick={() => void handleForgotPassword()}
          >
            <Mail size={16} />
            {sendingReset ? 'Đang gửi email khôi phục...' : 'Quên mật khẩu? Gửi link đặt lại qua Email'}
          </button>

          <div className="row" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            <Lock size={14} />
            <span>Chỉ tài khoản trong danh sách admin_users mới có quyền truy cập.</span>
          </div>
        </form>
      </section>
    </main>
  );
}
