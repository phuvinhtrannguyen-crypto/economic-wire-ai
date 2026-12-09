import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  AlertTriangle,
  Eye,
  EyeOff,
  KeyRound,
  RefreshCw,
  ShieldCheck,
  ShieldOff,
  UserCheck,
  UserPlus,
} from 'lucide-react';
import { useToast } from './ToastProvider';
import type { ManagedAccountRow } from '../types/database';
import { formatVnDateTime } from '../utils/formatters';
import { inspectPasswordInput, validateNewPasswordSafety } from '../utils/passwordCheck';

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
  const [showChangePassword, setShowChangePassword] = useState(false);
  const [updatingPassword, setUpdatingPassword] = useState(false);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  // 2. Create account state (super_admin)
  const [createEmail, setCreateEmail] = useState('');
  const [createPassword, setCreatePassword] = useState('');
  const [showCreatePassword, setShowCreatePassword] = useState(false);
  const [createRole, setCreateRole] = useState<'none' | 'admin' | 'super_admin'>('admin');
  const [creatingAccount, setCreatingAccount] = useState(false);

  // 3. Grant role state (super_admin)
  const [grantEmail, setGrantEmail] = useState('');
  const [grantRole, setGrantRole] = useState<'admin' | 'super_admin'>('admin');
  const [grantingRole, setGrantingRole] = useState(false);

  // 4. Managed accounts list & per-user password reset (super_admin)
  const [accounts, setAccounts] = useState<ManagedAccountRow[]>([]);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const [accountsError, setAccountsError] = useState<string | null>(null);
  const [mutatingUid, setMutatingUid] = useState<string | null>(null);
  const [resetTargetUid, setResetTargetUid] = useState<string | null>(null);
  const [resetPasswordValue, setResetPasswordValue] = useState('');
  const [showResetPassword, setShowResetPassword] = useState(true);

  const changePwInspect = inspectPasswordInput(newPassword);
  const confirmPwInspect = inspectPasswordInput(confirmPassword);
  const createPwInspect = inspectPasswordInput(createPassword);
  const resetPwInspect = inspectPasswordInput(resetPasswordValue);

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

  const invokeServerPasswordReset = async (
    password: string,
    targetUserId?: string,
  ): Promise<string | null> => {
    const body: Record<string, string> = {
      action: 'reset_password',
      password,
    };
    if (targetUserId) {
      body.target_user_id = targetUserId;
    }
    const { data, error } = await client.functions.invoke('admin-create-user', { body });
    if (error) return error.message;
    const resBody = data as { error?: string } | null;
    if (resBody?.error) return resBody.error;
    return null;
  };

  const handleChangePassword = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setPasswordError(null);

    const safetyErr = validateNewPasswordSafety(newPassword);
    if (safetyErr) {
      setPasswordError(safetyErr);
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError('Mật khẩu xác nhận không khớp.');
      return;
    }

    setUpdatingPassword(true);
    try {
      const { error: updateErr } = await client.auth.updateUser({ password: newPassword });
      if (updateErr) {
        const fallbackErr = await invokeServerPasswordReset(newPassword);
        if (fallbackErr) {
          setPasswordError(`Không đổi được mật khẩu: ${updateErr.message}`);
          return;
        }
      }

      const loginEmail = (adminEmail ?? '').trim().toLowerCase();
      if (loginEmail) {
        const { error: verifyErr } = await client.auth.signInWithPassword({
          email: loginEmail,
          password: newPassword,
        });
        if (verifyErr) {
          const fallbackErr = await invokeServerPasswordReset(newPassword);
          if (fallbackErr) {
            setPasswordError(
              `Đổi mật khẩu chưa xác thực được phiên đăng nhập mới: ${verifyErr.message}`,
            );
            return;
          }
          const { error: retryErr } = await client.auth.signInWithPassword({
            email: loginEmail,
            password: newPassword,
          });
          if (retryErr) {
            setPasswordError(
              `Xác thực đăng nhập lại với mật khẩu mới thất bại: ${retryErr.message}`,
            );
            return;
          }
        }
      }

      setNewPassword('');
      setConfirmPassword('');
      onPasswordUpdated?.();
      showToast('Đã cập nhật mật khẩu mới và xác thực đăng nhập thành công.', 'success');
    } finally {
      setUpdatingPassword(false);
    }
  };

  const handleCreateAccount = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmedEmail = createEmail.trim().toLowerCase();
    if (!trimmedEmail || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmedEmail)) {
      showToast('Email tài khoản mới không hợp lệ.', 'error');
      return;
    }
    const safetyErr = validateNewPasswordSafety(createPassword);
    if (safetyErr) {
      showToast(safetyErr, 'error');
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

  const handleAdminResetUserPassword = async (target: ManagedAccountRow) => {
    const safetyErr = validateNewPasswordSafety(resetPasswordValue);
    if (safetyErr) {
      showToast(safetyErr, 'error');
      return;
    }

    setMutatingUid(target.user_id);
    try {
      const resetErr = await invokeServerPasswordReset(resetPasswordValue, target.user_id);
      if (resetErr) {
        throw new Error(resetErr);
      }

      if (target.user_id === userId && adminEmail) {
        await client.auth.signInWithPassword({
          email: adminEmail.trim().toLowerCase(),
          password: resetPasswordValue,
        });
      }

      setResetPasswordValue('');
      setResetTargetUid(null);
      showToast(
        `Đã đặt lại mật khẩu cho ${target.email ?? target.user_id} thành công.`,
        'success',
      );
    } catch (err) {
      showToast(
        `Không đặt lại được mật khẩu: ${err instanceof Error ? err.message : 'Lỗi server'}`,
        'error',
      );
    } finally {
      setMutatingUid(null);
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

  const hasChangePwTypingHazard =
    changePwInspect.hasVietnameseDiacritics ||
    confirmPwInspect.hasVietnameseDiacritics ||
    changePwInspect.hasOuterWhitespace ||
    confirmPwInspect.hasOuterWhitespace;

  return (
    <section className="stack" aria-label="Tài khoản và phân quyền">
      {/* 1. Ô đổi mật khẩu */}
      <form className="card stack" onSubmit={(e) => void handleChangePassword(e)}>
        <div className="row-between" style={{ flexWrap: 'wrap', gap: 8 }}>
          <div className="row">
            <KeyRound size={18} color="var(--accent-cyan)" />
            <div>
              <h2 className="section-title">Đổi mật khẩu tài khoản</h2>
              <div className="page-subtitle">
                Tài khoản đang đăng nhập: {adminEmail ?? userId} ({adminRole})
              </div>
            </div>
          </div>
          <div className="row" style={{ gap: 8 }}>
            {isRecoveryMode && <span className="pill pill-accent">Khôi phục mật khẩu</span>}
            <button
              type="button"
              className="btn btn-secondary"
              style={{ minHeight: 36, padding: '6px 12px', fontSize: 13 }}
              onClick={() => setShowChangePassword((prev) => !prev)}
              aria-label={showChangePassword ? 'Ẩn mật khẩu mới' : 'Hiện mật khẩu mới'}
            >
              {showChangePassword ? <EyeOff size={15} /> : <Eye size={15} />}
              {showChangePassword ? 'Ẩn ký tự' : 'Hiện ký tự'}
            </button>
          </div>
        </div>

        {passwordError && (
          <div className="banner banner-error" role="alert">
            {passwordError}
          </div>
        )}

        {hasChangePwTypingHazard && (
          <div className="banner banner-warning" role="status">
            <div className="row" style={{ gap: 8, alignItems: 'flex-start' }}>
              <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <span>
                {changePwInspect.hasVietnameseDiacritics ||
                confirmPwInspect.hasVietnameseDiacritics
                  ? 'Phát hiện chữ Tiếng Việt có dấu trong ô mật khẩu (do đang bật Unikey/Telex). Hãy tắt bộ gõ Tiếng Việt và bấm "Hiện ký tự" để kiểm tra trước khi lưu!'
                  : 'Mật khẩu đang chứa dấu cách thừa ở đầu hoặc cuối.'}
              </span>
            </div>
          </div>
        )}

        <div className="grid-2">
          <div className="field">
            <label className="field-label" htmlFor="acc-new-password">
              Mật khẩu mới
            </label>
            <input
              id="acc-new-password"
              type={showChangePassword ? 'text' : 'password'}
              className="input"
              autoComplete="new-password"
              spellCheck={false}
              autoCapitalize="none"
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="Ít nhất 8 ký tự (tắt Unikey khi nhập)"
              required
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="acc-confirm-password">
              Xác nhận mật khẩu mới
            </label>
            <input
              id="acc-confirm-password"
              type={showChangePassword ? 'text' : 'password'}
              className="input"
              autoComplete="new-password"
              spellCheck={false}
              autoCapitalize="none"
              minLength={8}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="Nhập lại mật khẩu mới"
              required
            />
          </div>
        </div>

        <button type="submit" className="btn btn-primary" disabled={updatingPassword}>
          <KeyRound size={16} />
          {updatingPassword ? 'Đang cập nhật & xác thực...' : 'Đổi mật khẩu'}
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

              <div className="field">
                <label className="field-label" htmlFor="acc-create-email">
                  Email tài khoản mới
                </label>
                <input
                  id="acc-create-email"
                  type="email"
                  className="input"
                  value={createEmail}
                  onChange={(e) => setCreateEmail(e.target.value)}
                  placeholder="member@domain.com"
                  required
                />
              </div>

              <div className="field">
                <div className="row-between">
                  <label className="field-label" htmlFor="acc-create-password">
                    Mật khẩu khởi tạo
                  </label>
                  <button
                    type="button"
                    className="btn-ghost"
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
                    onClick={() => setShowCreatePassword((prev) => !prev)}
                  >
                    {showCreatePassword ? <EyeOff size={14} /> : <Eye size={14} />}
                    {showCreatePassword ? 'Ẩn' : 'Hiện'}
                  </button>
                </div>
                <input
                  id="acc-create-password"
                  type={showCreatePassword ? 'text' : 'password'}
                  className="input"
                  spellCheck={false}
                  autoCapitalize="none"
                  minLength={8}
                  value={createPassword}
                  onChange={(e) => setCreatePassword(e.target.value)}
                  placeholder="Ít nhất 8 ký tự (tắt Unikey)"
                  required
                />
              </div>

              {(createPwInspect.hasVietnameseDiacritics ||
                createPwInspect.hasOuterWhitespace) && (
                <div className="banner banner-warning">
                  {createPwInspect.hasVietnameseDiacritics
                    ? 'Mật khẩu khởi tạo đang có dấu Tiếng Việt (Unikey). Hãy tắt Unikey trước khi tạo!'
                    : 'Mật khẩu khởi tạo có khoảng trắng thừa ở đầu/cuối.'}
                </div>
              )}

              <div className="field">
                <label className="field-label" htmlFor="acc-create-role">
                  Quyền ban đầu
                </label>
                <select
                  id="acc-create-role"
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
              </div>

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

              <div className="field">
                <label className="field-label" htmlFor="acc-grant-email">
                  Email cần cấp quyền
                </label>
                <input
                  id="acc-grant-email"
                  type="email"
                  className="input"
                  value={grantEmail}
                  onChange={(e) => setGrantEmail(e.target.value)}
                  placeholder="user@domain.com"
                  required
                />
              </div>

              <div className="field">
                <label className="field-label" htmlFor="acc-grant-role">
                  Vai trò quản trị
                </label>
                <select
                  id="acc-grant-role"
                  className="select"
                  value={grantRole}
                  onChange={(e) => setGrantRole(e.target.value as 'admin' | 'super_admin')}
                >
                  <option value="admin">Admin</option>
                  <option value="super_admin">Super Admin</option>
                </select>
              </div>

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
                const isResettingThis = resetTargetUid === acc.user_id;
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

                    <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="btn btn-secondary"
                        disabled={isBusy}
                        onClick={() => {
                          if (isResettingThis) {
                            setResetTargetUid(null);
                            setResetPasswordValue('');
                          } else {
                            setResetTargetUid(acc.user_id);
                            setResetPasswordValue('');
                            setShowResetPassword(true);
                          }
                        }}
                      >
                        <KeyRound size={14} />
                        Đặt lại mật khẩu
                      </button>

                      {!isSelf && (
                        <>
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
                        </>
                      )}
                    </div>

                    {isResettingThis && (
                      <div
                        className="stack"
                        style={{
                          marginTop: 4,
                          padding: 10,
                          borderRadius: 8,
                          border: '1px solid var(--border-subtle)',
                          background: 'rgba(15, 23, 42, 0.5)',
                          gap: 8,
                        }}
                      >
                        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                          <input
                            type={showResetPassword ? 'text' : 'password'}
                            className="input"
                            style={{ flex: 1, minWidth: 200 }}
                            aria-label={`Mật khẩu đặt lại cho ${acc.email ?? acc.user_id}`}
                            spellCheck={false}
                            autoCapitalize="none"
                            value={resetPasswordValue}
                            onChange={(e) => setResetPasswordValue(e.target.value)}
                            placeholder="Nhập mật khẩu mới (>= 8 ký tự, tắt Unikey)"
                          />
                          <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={() => setShowResetPassword((prev) => !prev)}
                          >
                            {showResetPassword ? <EyeOff size={14} /> : <Eye size={14} />}
                            {showResetPassword ? 'Ẩn' : 'Hiện'}
                          </button>
                          <button
                            type="button"
                            className="btn btn-primary"
                            disabled={isBusy}
                            onClick={() => void handleAdminResetUserPassword(acc)}
                          >
                            {isBusy ? 'Đang lưu...' : 'Lưu mật khẩu mới'}
                          </button>
                        </div>
                        {(resetPwInspect.hasVietnameseDiacritics ||
                          resetPwInspect.hasOuterWhitespace) && (
                          <div className="banner banner-warning">
                            {resetPwInspect.hasVietnameseDiacritics
                              ? 'Đang có chữ Tiếng Việt có dấu (Unikey) — hãy tắt Unikey trước khi lưu!'
                              : 'Đang có khoảng trắng thừa ở đầu hoặc cuối mật khẩu.'}
                          </div>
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
