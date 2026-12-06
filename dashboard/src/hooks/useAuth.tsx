import { useCallback, useEffect, useState } from 'react';
import type { Session, SupabaseClient, User } from '@supabase/supabase-js';
import type { AdminUserRow } from '../types/database';

export type AuthState =
  | { status: 'loading' }
  | { status: 'unauthenticated'; error?: string }
  | { status: 'unauthorized'; user: User; errorDetail?: string }
  | { status: 'authorized'; user: User; admin: AdminUserRow };

export function useAdminAuth(client: SupabaseClient | null) {
  const [authState, setAuthState] = useState<AuthState>(
    client ? { status: 'loading' } : { status: 'unauthenticated' },
  );
  const [isRecoveryMode, setIsRecoveryMode] = useState(false);

  const verifyAdmin = useCallback(
    async (session: Session | null) => {
      if (!client) {
        setAuthState({ status: 'unauthenticated' });
        return;
      }
      if (!session?.user) {
        setAuthState({ status: 'unauthenticated' });
        return;
      }

      setAuthState({ status: 'loading' });

      const { data, error } = await client
        .from('admin_users')
        .select('id, user_id, email, role, is_active, created_by, created_at, updated_at')
        .eq('user_id', session.user.id)
        .eq('is_active', true)
        .maybeSingle();

      if (error || !data) {
        setAuthState({
          status: 'unauthorized',
          user: session.user,
          errorDetail: error?.message,
        });
        return;
      }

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
      setAuthState({ status: 'unauthenticated', error: error.message });
      return;
    }
    await verifyAdmin(data.session);
  }, [client, verifyAdmin]);

  useEffect(() => {
    if (!client) return;
    let active = true;

    void (async () => {
      const { data, error } = await client.auth.getSession();
      if (!active) return;
      if (error) {
        setAuthState({ status: 'unauthenticated', error: error.message });
        return;
      }
      await verifyAdmin(data.session);
    })();

    const { data: listener } = client.auth.onAuthStateChange((event, session) => {
      if (!active) return;
      if (event === 'PASSWORD_RECOVERY') {
        setIsRecoveryMode(true);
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
    setIsRecoveryMode(false);
    setAuthState({ status: 'unauthenticated' });
  }, [client]);

  const clearRecoveryMode = useCallback(() => {
    setIsRecoveryMode(false);
  }, []);

  return { authState, isRecoveryMode, clearRecoveryMode, recheckSession, signOut };
}
