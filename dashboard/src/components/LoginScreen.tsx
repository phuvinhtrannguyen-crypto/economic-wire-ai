import { useState, type FormEvent } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import { Lock, LogIn } from 'lucide-react';

interface LoginScreenProps {
  client: SupabaseClient;
  brandName?: string;
  initialError?: string | null;
}

export function LoginScreen({
  client,
  brandName = 'Economic Wire AI',
  initialError = null,
}: LoginScreenProps) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(initialError);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !password) {
      setError('Vui lòng nhập đầy đủ Email và Mật khẩu.');
      return;
    }

    setSubmitting(true);
    setError(null);
    const { error: authError } = await client.auth.signInWithPassword({
      email: trimmedEmail,
      password,
    });
    if (authError) {
      setError('Đăng nhập thất bại. Vui lòng kiểm tra email, mật khẩu hoặc cấu hình Supabase Auth.');
    }
    setSubmitting(false);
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
      <section className="card" style={{ maxWidth: 420, width: '100%' }}>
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

          <label className="field">
            <span className="field-label">Email quản trị</span>
            <input
              type="email"
              className="input"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="admin@example.com"
              required
            />
          </label>

          <label className="field">
            <span className="field-label">Mật khẩu</span>
            <input
              type="password"
              className="input"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              required
            />
          </label>

          <button type="submit" className="btn btn-primary btn-full" disabled={submitting}>
            <LogIn size={18} />
            {submitting ? 'Đang đăng nhập...' : 'Đăng nhập'}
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
