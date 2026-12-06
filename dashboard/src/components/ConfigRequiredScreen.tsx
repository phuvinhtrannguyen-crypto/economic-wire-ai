import { ShieldAlert, Terminal } from 'lucide-react';
import type { EnvConfigStatus } from '../lib/supabase';

interface ConfigRequiredScreenProps {
  envStatus: EnvConfigStatus;
}

export function ConfigRequiredScreen({ envStatus }: ConfigRequiredScreenProps) {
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
      <section className="card" style={{ maxWidth: 620, width: '100%' }}>
        <div className="stack">
          <div className="row">
            <div className="brand-mark">EW</div>
            <div>
              <h1 className="page-title">Chưa cấu hình kết nối Supabase</h1>
              <p className="page-subtitle">
                Dashboard tĩnh cần cấu hình khóa công khai để kết nối an toàn với Supabase Auth &amp; RLS.
              </p>
            </div>
          </div>

          <div className="banner banner-warning">
            <ShieldAlert size={18} style={{ flexShrink: 0, marginTop: 2 }} />
            <div>
              <strong>Thiếu hoặc chưa hợp lệ:</strong>{' '}
              <span className="mono">{envStatus.missingFields.join(', ')}</span>
              {envStatus.reason ? ` — ${envStatus.reason}` : ''}
            </div>
          </div>

          <div className="card-elevated stack" style={{ fontSize: 13 }}>
            <div className="row">
              <Terminal size={16} color="#38BDF8" />
              <strong>Hướng dẫn cấu hình cho GitHub Pages / máy cá nhân</strong>
            </div>
            <p style={{ margin: 0, color: 'var(--text-secondary)' }}>
              1. Tạo file <span className="mono">dashboard/.env.local</span> (khi chạy cục bộ) hoặc cấu hình Repository Variables trong GitHub Actions (<span className="mono">.github/workflows/deploy_dashboard.yml</span>):
            </p>
            <pre
              className="mono"
              style={{
                margin: 0,
                padding: 12,
                borderRadius: 8,
                background: '#080E1A',
                border: '1px solid var(--border-subtle)',
                overflowX: 'auto',
                fontSize: 12,
              }}
            >
              {`VITE_SUPABASE_URL=https://<project-ref>.supabase.co\nVITE_SUPABASE_ANON_KEY=<supabase-anon-public-key>`}
            </pre>
            <p style={{ margin: 0, color: 'var(--text-secondary)' }}>
              2. Chỉ sử dụng khóa công khai <span className="mono">anon</span> của Supabase; tuyệt đối không đưa khóa quản trị phía server vào biến <span className="mono">VITE_*</span> hoặc bundle frontend.
            </p>
          </div>
        </div>
      </section>
    </main>
  );
}
