import {
  Activity,
  Inbox,
  LayoutDashboard,
  LogOut,
  Radio,
  Settings,
} from 'lucide-react';
import { NavLink, Outlet } from 'react-router-dom';
import { formatVnDateTime } from '../utils/formatters';

interface AppShellProps {
  brandName: string;
  adminEmail: string | null;
  lastUpdatedAt: Date | null;
  onSignOut: () => void;
}

const NAV_ITEMS = [
  { to: '/', label: 'Tổng quan', icon: LayoutDashboard, end: true },
  { to: '/inbox', label: 'Hộp tin', icon: Inbox, end: false },
  { to: '/sources', label: 'Nguồn tin', icon: Radio, end: false },
  { to: '/settings', label: 'Cài đặt', icon: Settings, end: false },
  { to: '/logs', label: 'Nhật ký', icon: Activity, end: false },
];

export function AppShell({
  brandName,
  adminEmail,
  lastUpdatedAt,
  onSignOut,
}: AppShellProps) {
  const lastUpdatedLabel = lastUpdatedAt ? formatVnDateTime(lastUpdatedAt) : 'Đang đồng bộ...';

  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Điều hướng chính">
        <div>
          <div className="row">
            <div className="brand-mark">EW</div>
            <div style={{ minWidth: 0 }}>
              <div className="brand-title">{brandName}</div>
              <div className="brand-sub">Giờ hiển thị: Asia/Ho_Chi_Minh</div>
            </div>
          </div>

          <nav className="sidebar-nav">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  className={({ isActive }) => `sidebar-link${isActive ? ' active' : ''}`}
                >
                  <Icon size={18} />
                  <span>{item.label}</span>
                </NavLink>
              );
            })}
          </nav>
        </div>

        <div className="sidebar-footer">
          <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
            <div>Cập nhật lần cuối</div>
            <div className="mono" style={{ color: 'var(--text-primary)', marginTop: 2 }}>
              {lastUpdatedLabel}
            </div>
          </div>

          {adminEmail && (
            <div
              className="mono wrap-anywhere"
              style={{ fontSize: 12, color: 'var(--text-muted)' }}
            >
              {adminEmail}
            </div>
          )}

          <button type="button" className="btn btn-ghost btn-full" onClick={onSignOut}>
            <LogOut size={16} />
            Đăng xuất
          </button>
        </div>
      </aside>

      <div className="main-column">
        <header className="mobile-topbar">
          <div className="mobile-brand">
            <div className="brand-mark">EW</div>
            <div style={{ minWidth: 0 }}>
              <div className="brand-title">{brandName}</div>
              <div className="brand-sub">Cập nhật: {lastUpdatedLabel}</div>
            </div>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={onSignOut}
            aria-label="Đăng xuất"
          >
            <LogOut size={16} />
          </button>
        </header>

        <main className="page-container">
          <Outlet />
        </main>
      </div>

      <nav className="bottom-nav" aria-label="Điều hướng di động">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `bottom-nav-link${isActive ? ' active' : ''}`}
            >
              <Icon size={18} />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>
    </div>
  );
}
