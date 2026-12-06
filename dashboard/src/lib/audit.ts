import type { SupabaseClient } from '@supabase/supabase-js';

export interface AuditLogInput {
  actorId: string;
  action: string;
  entityType: string;
  entityId: string;
  details?: Record<string, unknown>;
}

export async function recordAdminAuditLog(
  client: SupabaseClient,
  input: AuditLogInput,
): Promise<void> {
  const { error } = await client.from('audit_logs').insert({
    actor_id: input.actorId,
    actor_type: 'admin',
    action: input.action,
    entity_type: input.entityType,
    entity_id: input.entityId,
    details: input.details ?? {},
  });
  if (error) {
    // Non-blocking telemetry log failure shouldn't crash primary UX, but surface in console
    console.warn('Không thể ghi audit_logs:', error.message);
  }
}
