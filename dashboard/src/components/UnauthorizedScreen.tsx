import { LogOut, RefreshCw, ShieldX } from 'lucide-react';

interface UnauthorizedScreenProps {
  email?: string | null;
  errorDetail?: string | null;
  onRetry: () => void;
  onSignOut: () => void;
}

export function UnauthorizedScreen({
  email,
  errorDetail,
  onRetry,
  onSignOut,
}: UnauthorizedScreenProps) {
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
      <section className="card" style={{ maxWidth: 500, width: '100%' }}>
        <div className="stack">
          <div className="row">
            <ShieldX size={28} color="#F43F5E" />
            <div>
              <h1 className="page-title">Tài khoản chưa được cấp quyền admin</h1>
              <p className="page-subtitle">
                Tài khoản <span className="mono">{email || 'hiện tại'}</span> không có trong bảng{' '}
                <span className="mono">admin_users</span> hoặc đang bị vô hiệu hóa.
              </p>
            </div>
          </div>

          {errorDetail && (
            <div className="banner banner-warning" role="status">
              Chi tiết kiểm tra RLS: {errorDetail}
            </div>
          )}

          <p style={{ margin: 0, fontSize: 13, color: 'var(--text-secondary)' }}>
            Hãy thêm <span className="mono">user_id</span> của tài khoản này vào bảng{' '}
            <span className="mono">public.admin_users</span> theo hướng dẫn tại{' '}
            <span className="mono">scripts/setup_admin.md</span>, sau đó bấm Kiểm tra lại.
          </p>

          <div className="row">
            <button type="button" className="btn btn-primary" onClick={onRetry}>
              <RefreshCw size={16} /> Kiểm tra lại
            </button>
            <button type="button" className="btn btn-ghost" onClick={onSignOut}>
              <LogOut size={16} /> Đăng xuất
            </button>
          </div>
        </div>
      </section>
    </main>
  );
}
