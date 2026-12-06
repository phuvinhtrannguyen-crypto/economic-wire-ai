import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import { KeyRound, RefreshCw, ShieldCheck, ShieldOff, UserCheck, UserPlus } from 'lucide-react';
import { useToast } from './ToastProvider';
import type { ManagedAccountRow } from '../types/database';
import { formatVnDateTime } from '../utils/formatters';

interface AccountSecurityPanelProps {
  client: SupabaseClient;
  userId: string;
  adminEmail: string | null;
  adminRole: 'admin' | 'super_admin';
  isRecoveryMode?: boolean;
  onPasswordUpdated?: () => void;
}

export function AccountSecurityPanel({
  client,
  userId,
  adminEmail,
  adminRole,
  isRecoveryMode = false,
  onPasswordUpdated,
}: AccountSecurityPanelProps) {
  const { showToast } = useToast();
  const isSuperAdmin = adminRole === 'super_admin';

  // 1. Change password state
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [updatingPassword, setUpdatingPassword] = useState(false);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  // 2. Create account state (super_admin)
  const [createEmail, setCreateEmail] = useState('');
  const [createPassword, setCreatePassword] = useState('');
  const [createRole, setCreateRole] = useState<'none' | 'admin' | 'super_admin'>('admin');
  const [creatingAccount, setCreatingAccount] = useState(false);

  // 3. Grant role state (super_admin)
  const [grantEmail, setGrantEmail] = useState('');
  const [grantRole, setGrantRole] = useState<'admin' | 'super_admin'>('admin');
  const [grantingRole, setGrantingRole] = useState(false);

  // 4. Managed accounts list (super_admin)
  const [accounts, setAccounts] = useState<ManagedAccountRow[]>([]);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const [accountsError, setAccountsError] = useState<string | null>(null);
  const [mutatingUid, setMutatingUid] = useState<string | null>(null);

  const loadAccounts = useCallback(async () => {
    if (!isSuperAdmin) return;
    setLoadingAccounts(true);
    setAccountsError(null);
    try {
      const { data, error } = await client.rpc('list_managed_accounts');
      if (error) {
        throw new Error(error.message);
      }
      setAccounts(Array.isArray(data) ? (data as ManagedAccountRow[]) : []);
    } catch (err) {
      setAccountsError(
        err instanceof Error ? err.message : 'Không tải được danh sách tài khoản.',
      );
    } finally {
      setLoadingAccounts(false);
    }
  }, [client, isSuperAdmin]);

  useEffect(() => {
    void loadAccounts();
  }, [loadAccounts]);

  const handleChangePassword = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setPasswordError(null);

    if (newPassword.length < 8) {
      setPasswordError('Mật khẩu mới phải có ít nhất 8 ký tự (khuyến nghị >= 12 ký tự).');
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError('Mật khẩu xác nhận không khớp.');
      return;
    }

    setUpdatingPassword(true);
    const { error } = await client.auth.updateUser({ password: newPassword });
    setUpdatingPassword(false);

    if (error) {
      setPasswordError(`Không đổi được mật khẩu: ${error.message}`);
      return;
    }

    setNewPassword('');
    setConfirmPassword('');
    onPasswordUpdated?.();
    showToast('Đã cập nhật mật khẩu mới thành công.', 'success');
  };

  const handleCreateAccount = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmedEmail = createEmail.trim().toLowerCase();
    if (!trimmedEmail || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
      showToast('Email tài khoản mới không hợp lệ.', 'error');
      return;
    }
    if (createPassword.length < 8) {
      showToast('Mật khẩu tài khoản mới tối thiểu 8 ký tự.', 'error');
      return;
    }

    setCreatingAccount(true);
    try {
      const { data, error } = await client.functions.invoke('admin-create-user', {
        body: {
          email: trimmedEmail,
          password: createPassword,
          role: createRole,
        },
      });
      if (error) {
        throw new Error(error.message);
      }
      const resBody = data as { error?: string } | null;
      if (resBody?.error) {
        throw new Error(resBody.error);
      }
      setCreateEmail('');
      setCreatePassword('');
      showToast(`Đã tạo tài khoản ${trimmedEmail} (${createRole}).`, 'success');
      await loadAccounts();
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Lỗi không xác định';
      showToast(`Không tạo được tài khoản: ${msg}`, 'error');
    } finally {
      setCreatingAccount(false);
    }
  };

  const handleGrantAdmin = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmedEmail = grantEmail.trim().toLowerCase();
    if (!trimmedEmail) {
      showToast('Nhập email tài khoản cần cấp quyền.', 'error');
      return;
    }

    setGrantingRole(true);
    try {
      const { error } = await client.rpc('grant_admin_by_email', {
        p_email: trimmedEmail,
        p_role: grantRole,
      });
      if (error) throw new Error(error.message);
      setGrantEmail('');
      showToast(`Đã cấp quyền ${grantRole} cho ${trimmedEmail}.`, 'success');
      await loadAccounts();
    } catch (err) {
      showToast(
        `Không cấp được quyền: ${err instanceof Error ? err.message : 'Lỗi RPC'}`,
        'error',
      );
    } finally {
      setGrantingRole(false);
    }
  };

  const handleToggleAccount = async (
    target: ManagedAccountRow,
    nextRole: 'admin' | 'super_admin',
    nextActive: boolean,
  ) => {
    setMutatingUid(target.user_id);
    try {
      if (target.admin_role === null && target.email) {
        const { error } = await client.rpc('grant_admin_by_email', {
          p_email: target.email,
          p_role: nextRole,
        });
        if (error) throw new Error(error.message);
      } else {
        const { error } = await client.rpc('set_admin_status', {
          p_target_user_id: target.user_id,
          p_role: nextRole,
          p_is_active: nextActive,
        });
        if (error) throw new Error(error.message);
      }
      showToast(`Đã cập nhật quyền cho ${target.email ?? target.user_id}.`, 'success');
      await loadAccounts();
    } catch (err) {
      showToast(
        `Lỗi cập nhật quyền: ${err instanceof Error ? err.message : 'Không xác định'}`,
        'error',
      );
    } finally {
      setMutatingUid(null);
    }
  };

  return (
    <section className="stack" aria-label="Tài khoản và phân quyền">
      {/* 1. Ô đổi mật khẩu */}
      <form className="card stack" onSubmit={(e) => void handleChangePassword(e)}>
        <div className="row-between">
          <div className="row">
            <KeyRound size={18} color="var(--accent-cyan)" />
            <div>
              <h2 className="section-title">Đổi mật khẩu tài khoản</h2>
              <div className="page-subtitle">
                Tài khoản đang đăng nhập: {adminEmail ?? userId} ({adminRole})
              </div>
            </div>
          </div>
          {isRecoveryMode && <span className="pill pill-accent">Khôi phục mật khẩu</span>}
        </div>

        {passwordError && (
          <div className="banner banner-error" role="alert">
            {passwordError}
          </div>
        )}

        <div className="grid-2">
          <label className="field">
            <span className="field-label">Mật khẩu mới</span>
            <input
              type="password"
              className="input"
              autoComplete="new-password"
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="Ít nhất 8 ký tự (khuyến nghị >= 12)"
              required
            />
          </label>

          <label className="field">
            <span className="field-label">Xác nhận mật khẩu mới</span>
            <input
              type="password"
              className="input"
              autoComplete="new-password"
              minLength={8}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="Nhập lại mật khẩu mới"
              required
            />
          </label>
        </div>

        <button type="submit" className="btn btn-primary" disabled={updatingPassword}>
          <KeyRound size={16} />
          {updatingPassword ? 'Đang cập nhật...' : 'Đổi mật khẩu'}
        </button>
      </form>

      {/* 2 & 3. Tạo tài khoản mới & Cấp quyền admin (chỉ super_admin) */}
      {isSuperAdmin && (
        <>
          <div className="grid-2">
            <form className="card stack" onSubmit={(e) => void handleCreateAccount(e)}>
              <div className="row">
                <UserPlus size={18} color="var(--accent-cyan)" />
                <h2 className="section-title">Tạo tài khoản mới</h2>
              </div>
              <p className="page-subtitle">
                Tạo user Supabase Auth (đã tắt tự đăng ký công khai) qua Edge Function bảo mật.
              </p>

              <label className="field">
                <span className="field-label">Email tài khoản mới</span>
                <input
                  type="email"
                  className="input"
                  value={createEmail}
                  onChange={(e) => setCreateEmail(e.target.value)}
                  placeholder="member@domain.com"
                  required
                />
              </label>

              <label className="field">
                <span className="field-label">Mật khẩu khởi tạo</span>
                <input
                  type="password"
                  className="input"
                  minLength={8}
                  value={createPassword}
                  onChange={(e) => setCreatePassword(e.target.value)}
                  placeholder="Ít nhất 8 ký tự"
                  required
                />
              </label>

              <label className="field">
                <span className="field-label">Quyền ban đầu</span>
                <select
                  className="select"
                  value={createRole}
                  onChange={(e) =>
                    setCreateRole(e.target.value as 'none' | 'admin' | 'super_admin')
                  }
                >
                  <option value="none">Chưa cấp quyền admin (chỉ tạo Auth)</option>
                  <option value="admin">Admin (duyệt bài, chỉnh cài đặt)</option>
                  <option value="super_admin">Super Admin (toàn quyền phân quyền)</option>
                </select>
              </label>

              <button type="submit" className="btn btn-primary" disabled={creatingAccount}>
                <UserPlus size={16} />
                {creatingAccount ? 'Đang tạo...' : 'Tạo tài khoản mới'}
              </button>
            </form>

            <form className="card stack" onSubmit={(e) => void handleGrantAdmin(e)}>
              <div className="row">
                <UserCheck size={18} color="var(--accent-green)" />
                <h2 className="section-title">Cấp quyền Admin cho tài khoản khác</h2>
              </div>
              <p className="page-subtitle">
                Áp dụng cho tài khoản đã tồn tại trong Supabase Auth nhưng chưa có trong{' '}
                <code>admin_users</code> hoặc cần đổi vai trò.
              </p>

              <label className="field">
                <span className="field-label">Email cần cấp quyền</span>
                <input
                  type="email"
                  className="input"
                  value={grantEmail}
                  onChange={(e) => setGrantEmail(e.target.value)}
                  placeholder="user@domain.com"
                  required
                />
              </label>

              <label className="field">
                <span className="field-label">Vai trò quản trị</span>
                <select
                  className="select"
                  value={grantRole}
                  onChange={(e) => setGrantRole(e.target.value as 'admin' | 'super_admin')}
                >
                  <option value="admin">Admin</option>
                  <option value="super_admin">Super Admin</option>
                </select>
              </label>

              <button type="submit" className="btn btn-secondary" disabled={grantingRole}>
                <ShieldCheck size={16} />
                {grantingRole ? 'Đang cấp quyền...' : 'Cấp quyền Admin'}
              </button>
            </form>
          </div>

          <section className="card stack">
            <div className="row-between">
              <h2 className="section-title">Danh sách tài khoản hệ thống</h2>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => void loadAccounts()}
                disabled={loadingAccounts}
              >
                <RefreshCw size={15} />
                Làm mới
              </button>
            </div>

            {accountsError && <div className="banner banner-warning">{accountsError}</div>}

            {!accountsError && accounts.length === 0 && !loadingAccounts && (
              <div className="empty-state">Chưa tải được danh sách tài khoản nào.</div>
            )}

            <div className="stack">
              {accounts.map((acc) => {
                const isSelf = acc.user_id === userId;
                const isBusy = mutatingUid === acc.user_id;
                const activeAdmin = Boolean(acc.admin_role && acc.is_active);
                return (
                  <div key={acc.user_id} className="card-elevated stack" style={{ gap: 8 }}>
                    <div className="row-between" style={{ flexWrap: 'wrap' }}>
                      <div>
                        <strong style={{ fontSize: 14 }}>{acc.email ?? acc.user_id}</strong>
                        <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                          Đăng nhập cuối: {formatVnDateTime(acc.last_sign_in_at)}
                        </div>
                      </div>
                      <div className="row" style={{ gap: 6 }}>
                        {acc.admin_role ? (
                          <span className={`pill ${activeAdmin ? 'pill-green' : 'pill-red'}`}>
                            {acc.admin_role} {acc.is_active ? '(Hoạt động)' : '(Đã khóa)'}
                          </span>
                        ) : (
                          <span className="pill">Chưa có quyền admin</span>
                        )}
                        {isSelf && <span className="pill pill-accent">Bạn</span>}
                      </div>
                    </div>

                    {!isSelf && (
                      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                        {acc.admin_role === null ? (
                          <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={isBusy}
                            onClick={() => void handleToggleAccount(acc, 'admin', true)}
                          >
                            <ShieldCheck size={14} />
                            Cấp quyền Admin
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="btn btn-secondary"
                              disabled={isBusy}
                              onClick={() =>
                                void handleToggleAccount(
                                  acc,
                                  acc.admin_role === 'super_admin' ? 'admin' : 'super_admin',
                                  true,
                                )
                              }
                            >
                              Đổi thành{' '}
                              {acc.admin_role === 'super_admin' ? 'Admin' : 'Super Admin'}
                            </button>
                            <button
                              type="button"
                              className={`btn ${acc.is_active ? 'btn-danger' : 'btn-primary'}`}
                              disabled={isBusy}
                              onClick={() =>
                                void handleToggleAccount(acc, acc.admin_role!, !acc.is_active)
                              }
                            >
                              {acc.is_active ? (
                                <>
                                  <ShieldOff size={14} /> Khóa quyền
                                </>
                              ) : (
                                <>
                                  <ShieldCheck size={14} /> Mở lại quyền
                                </>
                              )}
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        </>
      )}
    </section>
  );
}
