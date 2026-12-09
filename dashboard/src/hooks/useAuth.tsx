import { useCallback, useEffect, useRef, useState } from 'react';
import type { EmailOtpType, Session, SupabaseClient, User } from '@supabase/supabase-js';
import type { AdminUserRow } from '../types/database';

export type AuthState =
  | { status: 'loading' }
  | { status: 'unauthenticated'; error?: string }
  | { status: 'unauthorized'; user: User; errorDetail?: string }
  | { status: 'authorized'; user: User; admin: AdminUserRow };

function detectUrlRecoveryHint(): boolean {
  if (typeof window === 'undefined') return false;
  const hash = window.location.hash || '';
  const search = window.location.search || '';
  return hash.includes('type=recovery') || search.includes('type=recovery');
}

export function useAdminAuth(client: SupabaseClient | null) {
  const [authState, setAuthState] = useState<AuthState>(
    client ? { status: 'loading' } : { status: 'unauthenticated' },
  );
  const [isRecoveryMode, setIsRecoveryMode] = useState<boolean>(() => detectUrlRecoveryHint());
  const authorizedUserIdRef = useRef<string | null>(null);

  const verifyAdmin = useCallback(
    async (session: Session | null) => {
      if (!client) {
        authorizedUserIdRef.current = null;
        setAuthState({ status: 'unauthenticated' });
        return;
      }
      if (!session?.user) {
        authorizedUserIdRef.current = null;
        setAuthState({ status: 'unauthenticated' });
        return;
      }

      // Avoid unmounting active pages (such as SettingsPage during password updates
      // or background token refreshes) when the same user is already authorized.
      if (authorizedUserIdRef.current !== session.user.id) {
        setAuthState({ status: 'loading' });
      }

      const { data, error } = await client
        .from('admin_users')
        .select('id, user_id, email, role, is_active, created_by, created_at, updated_at')
        .eq('user_id', session.user.id)
        .eq('is_active', true)
        .maybeSingle();

      if (error || !data) {
        authorizedUserIdRef.current = null;
        setAuthState({
          status: 'unauthorized',
          user: session.user,
          errorDetail: error?.message,
        });
        return;
      }

      authorizedUserIdRef.current = session.user.id;
      setAuthState({
        status: 'authorized',
        user: session.user,
        admin: data as AdminUserRow,
      });
    },
    [client],
  );

  const recheckSession = useCallback(async () => {
    if (!client) return;
    const { data, error } = await client.auth.getSession();
    if (error) {
      authorizedUserIdRef.current = null;
      setAuthState({ status: 'unauthenticated', error: error.message });
      return;
    }
    await verifyAdmin(data.session);
  }, [client, verifyAdmin]);

  useEffect(() => {
    if (!client) return;
    let active = true;

    void (async () => {
      // Support ?token_hash=...&type=recovery email links cleanly alongside HashRouter
      if (typeof window !== 'undefined' && window.location.search) {
        const params = new URLSearchParams(window.location.search);
        const tokenHash = params.get('token_hash');
        const otpType = params.get('type') as EmailOtpType | null;
        if (tokenHash && otpType && typeof client.auth.verifyOtp === 'function') {
          const { data: otpData, error: otpErr } = await client.auth.verifyOtp({
            token_hash: tokenHash,
            type: otpType,
          });
          if (!active) return;
          window.history.replaceState({}, '', `${window.location.pathname}#/settings`);
          if (!otpErr && otpData?.session) {
            if (otpType === 'recovery') {
              setIsRecoveryMode(true);
            }
            await verifyAdmin(otpData.session);
            return;
          }
        }
      }

      if (
        typeof window !== 'undefined' &&
        (window.location.hash.includes('access_token=') ||
          window.location.hash.includes('type=recovery'))
      ) {
        if (window.location.hash.includes('type=recovery')) {
          setIsRecoveryMode(true);
        }
      }

      const { data, error } = await client.auth.getSession();
      if (!active) return;
      if (
        typeof window !== 'undefined' &&
        window.location.hash.includes('access_token=')
      ) {
        window.history.replaceState({}, '', `${window.location.pathname}#/settings`);
      }
      if (error) {
        authorizedUserIdRef.current = null;
        setAuthState({ status: 'unauthenticated', error: error.message });
        return;
      }
      await verifyAdmin(data.session);
    })();

    const { data: listener } = client.auth.onAuthStateChange((event, session) => {
      if (!active) return;
      if (event === 'PASSWORD_RECOVERY') {
        setIsRecoveryMode(true);
        if (
          typeof window !== 'undefined' &&
          window.location.hash.includes('access_token=')
        ) {
          window.history.replaceState({}, '', `${window.location.pathname}#/settings`);
        }
      }
      void verifyAdmin(session);
    });

    return () => {
      active = false;
      listener.subscription.unsubscribe();
    };
  }, [client, verifyAdmin]);

  const signOut = useCallback(async () => {
    if (!client) return;
    await client.auth.signOut();
    authorizedUserIdRef.current = null;
    setIsRecoveryMode(false);
    setAuthState({ status: 'unauthenticated' });
  }, [client]);

  const clearRecoveryMode = useCallback(() => {
    setIsRecoveryMode(false);
  }, []);

  return { authState, isRecoveryMode, clearRecoveryMode, recheckSession, signOut };
}
