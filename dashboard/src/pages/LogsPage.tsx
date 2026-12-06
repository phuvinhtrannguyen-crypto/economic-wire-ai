import { useCallback, useEffect, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ExternalLink,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { NotificationStatusBadge, RunStatusBadge } from '../components/StatusBadge';
import { useToast } from '../components/ToastProvider';
import { recordAdminAuditLog } from '../lib/audit';
import type { NotificationRow, NotificationStatus, RunRow } from '../types/database';
import {
  formatDurationSeconds,
  formatVnDateTime,
  sanitizeExternalUrl,
  sanitizeLogText,
} from '../utils/formatters';

interface LogsPageProps {
  client: SupabaseClient;
  userId: string;
  onDataLoaded: () => void;
}

export function LogsPage({ client, userId, onDataLoaded }: LogsPageProps) {
  const { showToast } = useToast();
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [notifications, setNotifications] = useState<NotificationRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notifFilter, setNotifFilter] = useState<'attention' | 'all'>('attention');
  const [updatingNotifId, setUpdatingNotifId] = useState<string | null>(null);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      let notifQuery = client
        .from('notifications')
        .select('*')
        .order('created_at', { ascending: false })
        .limit(100);

      if (notifFilter === 'attention') {
        notifQuery = notifQuery.in('status', ['delivery_unknown', 'failed', 'pending', 'leased']);
      }

      const [runsRes, notifRes] = await Promise.all([
        client.from('runs').select('*').order('started_at', { ascending: false }).limit(50),
        notifQuery,
      ]);

      if (runsRes.error) throw new Error(runsRes.error.message);
      if (notifRes.error) throw new Error(notifRes.error.message);

      setRuns((runsRes.data ?? []) as RunRow[]);
      setNotifications((notifRes.data ?? []) as NotificationRow[]);
      onDataLoaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không tải được nhật ký hệ thống.');
    } finally {
      setLoading(false);
    }
  }, [client, notifFilter, onDataLoaded]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  const handleNotificationAction = async (
    row: NotificationRow,
    nextStatus: Extract<NotificationStatus, 'skipped' | 'cancelled' | 'pending'>,
  ) => {
    setUpdatingNotifId(row.id);
    try {
      const updatePatch: Record<string, unknown> = { status: nextStatus };
      if (nextStatus === 'pending') {
        updatePatch.next_retry_at = new Date().toISOString();
        updatePatch.lease_token = null;
        updatePatch.lease_expires_at = null;
      }

      const { data, error: updErr } = await client
        .from('notifications')
        .update(updatePatch)
        .eq('id', row.id)
        .select('*')
        .single();

      if (updErr) throw new Error(updErr.message);

      const updated = data as NotificationRow;
      setNotifications((prev) => prev.map((n) => (n.id === row.id ? updated : n)));

      await recordAdminAuditLog(client, {
        actorId: userId,
        action: `notification_marked_${nextStatus}`,
        entityType: 'notification',
        entityId: row.id,
        details: { previous_status: row.status, new_status: nextStatus },
      });

      const label =
        nextStatus === 'skipped'
          ? 'Đã đánh dấu đã kiểm tra (skipped).'
          : nextStatus === 'cancelled'
            ? 'Đã hủy gửi thông báo.'
            : 'Đã đưa lại vào hàng chờ gửi lại.';
      showToast(label, 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Không cập nhật được thông báo.', 'error');
    } finally {
      setUpdatingNotifId(null);
    }
  };

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">Nhật ký &amp; Hàng chờ Telegram</h1>
          <p className="page-subtitle">
            Theo dõi từng lượt chạy <span className="mono">runs</span>, lỗi nguồn và xử lý thông báo{' '}
            <span className="mono">delivery_unknown</span> / <span className="mono">failed</span>.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void loadLogs()}
          disabled={loading}
        >
          <RefreshCw size={16} /> Làm mới
        </button>
      </div>

      {error && (
        <div className="banner banner-error" role="alert">
          Lỗi tải nhật ký: {error}
        </div>
      )}

      <section className="card stack">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0, fontSize: 16 }}>Thông báo Telegram cần xử lý</h2>
            <p className="page-subtitle">
              Nếu trạng thái là <span className="mono">delivery_unknown</span>, hãy kiểm tra nhóm/kênh Telegram trước khi bấm Thử lại để tránh gửi trùng.
            </p>
          </div>

          <div className="tab-bar">
            <button
              type="button"
              className={`tab-btn ${notifFilter === 'attention' ? 'active' : ''}`}
              onClick={() => setNotifFilter('attention')}
            >
              Lỗi / Chờ xử lý
            </button>
            <button
              type="button"
              className={`tab-btn ${notifFilter === 'all' ? 'active' : ''}`}
              onClick={() => setNotifFilter('all')}
            >
              Tất cả
            </button>
          </div>
        </div>

        {loading ? (
          <div className="skeleton" style={{ height: 120 }} />
        ) : notifications.length === 0 ? (
          <div className="empty-state">
            Không có thông báo nào cần xử lý trong mục này.
          </div>
        ) : (
          <div className="stack">
            {notifications.map((notif) => {
              const safeSrcUrl = sanitizeExternalUrl(notif.source_url);
              const cleanErr = sanitizeLogText(notif.last_error, 260);
              return (
                <article key={notif.id} className="card-elevated stack" style={{ gap: 8 }}>
                  <div className="row-between">
                    <div className="row">
                      <NotificationStatusBadge status={notif.status} />
                      <span className="badge badge-slate">{notif.kind}</span>
                      <span className="mono" style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                        Lần thử: {notif.attempts}
                      </span>
                    </div>
                    <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                      {formatVnDateTime(notif.created_at)}
                    </span>
                  </div>

                  {notif.status === 'delivery_unknown' && (
                    <div className="banner banner-warning" style={{ fontSize: 12 }}>
                      <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                      <span>
                        <strong>Hướng dẫn xử lý:</strong> API Telegram timeout sau khi gửi. Nếu tin đã xuất hiện trên Telegram, chọn <em>Đã kiểm tra (Skipped)</em> hoặc <em>Hủy</em>; chỉ chọn <em>Thử lại</em> khi chắc chắn tin chưa tới kênh.
                      </span>
                    </div>
                  )}

                  <div className="wrap-anywhere" style={{ fontSize: 13 }}>
                    {sanitizeLogText(notif.message_text, 240)}
                  </div>

                  {cleanErr && (
                    <div style={{ fontSize: 12, color: '#FDA4AF' }} className="wrap-anywhere">
                      Lỗi: {cleanErr}
                    </div>
                  )}

                  <div className="row" style={{ fontSize: 12 }}>
                    {notif.draft_id && (
                      <Link to={`/drafts/${notif.draft_id}`} className="btn btn-sm">
                        Mở bản tin
                      </Link>
                    )}
                    {safeSrcUrl && (
                      <a
                        href={safeSrcUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="btn btn-ghost btn-sm"
                      >
                        Nguồn gốc <ExternalLink size={13} />
                      </a>
                    )}

                    <button
                      type="button"
                      className="btn btn-success btn-sm"
                      disabled={updatingNotifId === notif.id || notif.status === 'skipped'}
                      onClick={() => void handleNotificationAction(notif, 'skipped')}
                    >
                      <CheckCircle2 size={14} /> Đã kiểm tra (Skipped)
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={updatingNotifId === notif.id || notif.status === 'cancelled'}
                      onClick={() => void handleNotificationAction(notif, 'cancelled')}
                    >
                      <Ban size={14} /> Hủy gửi (Cancelled)
                    </button>
                    <button
                      type="button"
                      className="btn btn-warning btn-sm"
                      disabled={updatingNotifId === notif.id || notif.status === 'sent'}
                      onClick={() => void handleNotificationAction(notif, 'pending')}
                    >
                      <RotateCcw size={14} /> Thử lại (Retry)
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      <section className="card stack">
        <h2 style={{ margin: 0, fontSize: 16 }}>Lịch sử lượt chạy (runs)</h2>

        {loading ? (
          <div className="skeleton" style={{ height: 200 }} />
        ) : runs.length === 0 ? (
          <div className="empty-state">Chưa có lượt chạy nào trong bảng runs.</div>
        ) : (
          <div className="stack">
            {runs.map((run) => {
              const errorEntries = Object.entries(run.source_errors ?? {});
              return (
                <article key={run.id} className="card-elevated stack" style={{ gap: 8 }}>
                  <div className="row-between">
                    <div className="row">
                      <RunStatusBadge status={run.status} />
                      <span className="badge badge-slate mono">{run.job_name}</span>
                      <span className={`badge ${run.dry_run ? 'badge-amber' : 'badge-cyan'}`}>
                        {run.dry_run ? 'Dry-run' : 'Live'}
                      </span>
                    </div>
                    <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                      {formatVnDateTime(run.started_at)} ·{' '}
                      {formatDurationSeconds(run.started_at, run.finished_at)}
                    </span>
                  </div>

                  <div
                    className="row"
                    style={{ gap: 14, fontSize: 12, color: 'var(--text-secondary)' }}
                  >
                    <span>
                      Nguồn: {run.sources_checked} (lỗi {run.sources_failed})
                    </span>
                    <span>
                      Bài cào: {run.articles_fetched} (mới {run.articles_new})
                    </span>
                    <span>Events: {run.events_clustered}</span>
                    <span>
                      AI: {run.ai_calls_used} calls / {run.ai_cache_hits} cache
                    </span>
                    <span>
                      Drafts: +{run.drafts_created} / ~{run.drafts_updated}
                    </span>
                    <span>
                      Telegram: {run.notifications_sent}/{run.notifications_queued}
                    </span>
                  </div>

                  {run.notes && (
                    <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                      Ghi chú: {sanitizeLogText(run.notes, 240)}
                    </div>
                  )}

                  {errorEntries.length > 0 && (
                    <details>
                      <summary style={{ cursor: 'pointer', fontSize: 12, color: '#FDA4AF' }}>
                        Xem {errorEntries.length} lỗi nguồn được làm sạch
                      </summary>
                      <ul
                        style={{
                          margin: '8px 0 0',
                          paddingLeft: 18,
                          fontSize: 12,
                          color: 'var(--text-secondary)',
                        }}
                      >
                        {errorEntries.map(([srcId, errMsg]) => (
                          <li key={srcId} className="wrap-anywhere">
                            <span className="mono">{sanitizeLogText(srcId, 60)}:</span>{' '}
                            {sanitizeLogText(String(errMsg), 220)}
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
