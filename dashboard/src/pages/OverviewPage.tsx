import { useCallback, useEffect, useMemo, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  FileCheck2,
  RefreshCw,
  Send,
  Share2,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { OverviewSvgChart, type ChartPoint } from '../components/OverviewSvgChart';
import {
  DraftStatusBadge,
  RunStatusBadge,
  ScoreBadge,
  VerificationBadge,
} from '../components/StatusBadge';
import type {
  AiCacheRow,
  DraftRow,
  EventRow,
  NotificationRow,
  RunRow,
  SourceRow,
} from '../types/database';
import {
  extractTokenUsageTotal,
  formatNumberVi,
  formatRelativeMinutes,
  formatVnDateTime,
  getTopicLabel,
  toVnDayKey,
  toVnDayLabel,
} from '../utils/formatters';

interface OverviewPageProps {
  client: SupabaseClient;
  onDataLoaded: () => void;
}

export function OverviewPage({ client, onDataLoaded }: OverviewPageProps) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [drafts, setDrafts] = useState<
    Pick<
      DraftRow,
      | 'id'
      | 'status'
      | 'verification_status'
      | 'total_score'
      | 'is_breaking'
      | 'headline_vi'
      | 'headline_en'
      | 'topic'
      | 'created_at'
    >[]
  >([]);
  const [events, setEvents] = useState<Pick<EventRow, 'id' | 'first_seen_at' | 'verification_status'>[]>([]);
  const [notifications, setNotifications] = useState<
    Pick<NotificationRow, 'id' | 'status' | 'created_at' | 'sent_at'>[]
  >([]);
  const [sources, setSources] = useState<
    Pick<SourceRow, 'id' | 'enabled' | 'consecutive_failures' | 'last_error'>[]
  >([]);
  const [aiCacheRows, setAiCacheRows] = useState<Pick<AiCacheRow, 'id' | 'token_usage' | 'created_at'>[]>([]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [runsRes, draftsRes, eventsRes, notifRes, sourcesRes, aiRes] = await Promise.all([
        client.from('runs').select('*').order('started_at', { ascending: false }).limit(20),
        client
          .from('drafts')
          .select(
            'id, status, verification_status, total_score, is_breaking, headline_vi, headline_en, topic, created_at',
          )
          .order('created_at', { ascending: false })
          .limit(300),
        client
          .from('events')
          .select('id, first_seen_at, verification_status')
          .order('first_seen_at', { ascending: false })
          .limit(300),
        client
          .from('notifications')
          .select('id, status, created_at, sent_at')
          .order('created_at', { ascending: false })
          .limit(300),
        client.from('sources').select('id, enabled, consecutive_failures, last_error'),
        client
          .from('ai_cache')
          .select('id, token_usage, created_at')
          .order('created_at', { ascending: false })
          .limit(300),
      ]);

      const firstError =
        runsRes.error ||
        draftsRes.error ||
        eventsRes.error ||
        notifRes.error ||
        sourcesRes.error ||
        aiRes.error;

      if (firstError) {
        throw new Error(firstError.message);
      }

      setRuns((runsRes.data ?? []) as RunRow[]);
      setDrafts((draftsRes.data ?? []) as typeof drafts);
      setEvents((eventsRes.data ?? []) as typeof events);
      setNotifications((notifRes.data ?? []) as typeof notifications);
      setSources((sourcesRes.data ?? []) as typeof sources);
      setAiCacheRows((aiRes.data ?? []) as typeof aiCacheRows);
      onDataLoaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không tải được dữ liệu tổng quan.');
    } finally {
      setLoading(false);
    }
  }, [client, onDataLoaded]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const metrics = useMemo(() => {
    const latestRun = runs[0] ?? null;
    const totalArticlesFetched = runs.reduce((acc, r) => acc + (r.articles_fetched || 0), 0);
    const totalArticlesNew = runs.reduce((acc, r) => acc + (r.articles_new || 0), 0);
    const totalAiCalls = runs.reduce((acc, r) => acc + (r.ai_calls_used || 0), 0);
    const totalAiCacheHits = runs.reduce((acc, r) => acc + (r.ai_cache_hits || 0), 0);

    const cutoff24h = Date.now() - 24 * 3600 * 1000;
    const newEvents24h = events.filter(
      (ev) => new Date(ev.first_seen_at).getTime() >= cutoff24h,
    ).length;

    const verifiedDrafts = drafts.filter((d) => d.verification_status === 'verified').length;
    const pendingReviewDrafts = drafts.filter((d) =>
      d.status === 'new' || d.status === 'needs_review' || d.status === 'ready',
    );
    const publishedManualCount = drafts.filter((d) => d.status === 'published_manual').length;

    const sentTelegramCount = notifications.filter((n) => n.status === 'sent').length;
    const alertNotifications = notifications.filter(
      (n) => n.status === 'delivery_unknown' || n.status === 'failed',
    ).length;

    const enabledSources = sources.filter((s) => s.enabled).length;
    const failingSources = sources.filter(
      (s) => s.consecutive_failures > 0 || Boolean(s.last_error),
    ).length;

    const totalAiTokens = aiCacheRows.reduce(
      (acc, row) => acc + extractTokenUsageTotal(row.token_usage),
      0,
    );

    const priorityQueue = [...pendingReviewDrafts]
      .sort((a, b) => b.total_score - a.total_score)
      .slice(0, 5);

    return {
      latestRun,
      totalArticlesFetched,
      totalArticlesNew,
      newEvents24h,
      totalEvents: events.length,
      verifiedDrafts,
      pendingReviewCount: pendingReviewDrafts.length,
      publishedManualCount,
      sentTelegramCount,
      alertNotifications,
      enabledSources,
      totalSources: sources.length,
      failingSources,
      totalAiTokens,
      totalAiCalls,
      totalAiCacheHits,
      priorityQueue,
    };
  }, [runs, drafts, events, notifications, sources, aiCacheRows]);

  const chartPoints = useMemo<ChartPoint[]>(() => {
    const dayMap = new Map<string, ChartPoint>();
    const now = new Date();
    for (let i = 6; i >= 0; i--) {
      const d = new Date(now.getTime() - i * 86_400_000);
      const key = toVnDayKey(d);
      if (key) {
        dayMap.set(key, {
          key,
          label: toVnDayLabel(d),
          totalDrafts: 0,
          verifiedDrafts: 0,
          sentTelegram: 0,
        });
      }
    }

    for (const draft of drafts) {
      const key = toVnDayKey(draft.created_at);
      const bucket = dayMap.get(key);
      if (bucket) {
        bucket.totalDrafts += 1;
        if (draft.verification_status === 'verified') {
          bucket.verifiedDrafts += 1;
        }
      }
    }

    for (const notif of notifications) {
      if (notif.status === 'sent' && notif.sent_at) {
        const key = toVnDayKey(notif.sent_at);
        const bucket = dayMap.get(key);
        if (bucket) {
          bucket.sentTelegram += 1;
        }
      }
    }

    return Array.from(dayMap.values());
  }, [drafts, notifications]);

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">Tổng quan hệ thống</h1>
          <p className="page-subtitle">
            Theo dõi hiệu suất thu thập, xác minh, hàng chờ duyệt và đăng X thủ công.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void loadData()}
          disabled={loading}
        >
          <RefreshCw size={16} />
          {loading ? 'Đang tải...' : 'Làm mới'}
        </button>
      </div>

      {error && (
        <div className="banner banner-error" role="alert">
          <AlertTriangle size={18} style={{ flexShrink: 0 }} />
          <div>
            <strong>Lỗi tải dữ liệu:</strong> {error}
          </div>
        </div>
      )}

      {metrics.alertNotifications > 0 && (
        <div className="banner banner-warning">
          <AlertTriangle size={18} style={{ flexShrink: 0 }} />
          <div className="row-between" style={{ flex: 1 }}>
            <span>
              Có <strong>{metrics.alertNotifications}</strong> thông báo Telegram ở trạng thái lỗi hoặc{' '}
              <span className="mono">delivery_unknown</span> cần kiểm tra thủ công.
            </span>
            <Link to="/logs" className="btn btn-warning btn-sm">
              Xem Nhật ký
            </Link>
          </div>
        </div>
      )}

      {loading && runs.length === 0 && drafts.length === 0 ? (
        <div className="kpi-grid">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="kpi-card">
              <div className="skeleton" style={{ height: 14, width: '60%' }} />
              <div className="skeleton" style={{ height: 28, width: '40%', marginTop: 6 }} />
              <div className="skeleton" style={{ height: 12, width: '80%', marginTop: 6 }} />
            </div>
          ))}
        </div>
      ) : (
        <section className="kpi-grid" aria-label="Chỉ số tổng quan">
          <div className="kpi-card">
            <span className="kpi-label">Tin đã cào (gần đây)</span>
            <span className="kpi-value" style={{ color: 'var(--accent-cyan)' }}>
              {formatNumberVi(metrics.totalArticlesFetched)}
            </span>
            <span className="kpi-meta">
              {formatNumberVi(metrics.totalArticlesNew)} bài mới (20 lượt gần nhất)
            </span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">Event mới (24h)</span>
            <span className="kpi-value">{formatNumberVi(metrics.newEvents24h)}</span>
            <span className="kpi-meta">Tổng gần đây: {formatNumberVi(metrics.totalEvents)} events</span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">
              <CheckCircle2 size={14} color="#10B981" /> Bản tin Verified
            </span>
            <span className="kpi-value" style={{ color: 'var(--accent-emerald)' }}>
              {formatNumberVi(metrics.verifiedDrafts)}
            </span>
            <span className="kpi-meta">Trên tổng {formatNumberVi(drafts.length)} bản tin</span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">
              <FileCheck2 size={14} color="#F59E0B" /> Cần duyệt
            </span>
            <span className="kpi-value" style={{ color: 'var(--accent-amber)' }}>
              {formatNumberVi(metrics.pendingReviewCount)}
            </span>
            <span className="kpi-meta">Trạng thái new / needs_review / ready</span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">
              <Send size={14} color="#38BDF8" /> Đã gửi Telegram
            </span>
            <span className="kpi-value">{formatNumberVi(metrics.sentTelegramCount)}</span>
            <span className="kpi-meta">Outbox trạng thái sent</span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">
              <Share2 size={14} color="#10B981" /> Đã đăng X (thủ công)
            </span>
            <span className="kpi-value">{formatNumberVi(metrics.publishedManualCount)}</span>
            <span className="kpi-meta">100% xác nhận bởi admin</span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">Nguồn tin lỗi</span>
            <span
              className="kpi-value"
              style={{
                color: metrics.failingSources > 0 ? 'var(--accent-rose)' : 'var(--accent-emerald)',
              }}
            >
              {formatNumberVi(metrics.failingSources)}
            </span>
            <span className="kpi-meta">
              {metrics.enabledSources}/{metrics.totalSources} nguồn đang bật
            </span>
          </div>

          <div className="kpi-card">
            <span className="kpi-label">
              <Cpu size={14} color="#38BDF8" /> Token AI đã dùng
            </span>
            <span className="kpi-value">{formatNumberVi(metrics.totalAiTokens)}</span>
            <span className="kpi-meta">
              {metrics.totalAiCalls} API calls · {metrics.totalAiCacheHits} cache hits
            </span>
          </div>
        </section>
      )}

      <section className="card stack">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0, fontSize: 16 }}>Lần chạy gần nhất</h2>
            <p className="page-subtitle">
              {metrics.latestRun
                ? `${formatVnDateTime(metrics.latestRun.started_at)} (${formatRelativeMinutes(metrics.latestRun.started_at)})`
                : 'Chưa có lượt chạy nào được ghi nhận trong bảng runs.'}
            </p>
          </div>

          {metrics.latestRun && (
            <div className="row">
              <RunStatusBadge status={metrics.latestRun.status} />
              <span className={`badge ${metrics.latestRun.dry_run ? 'badge-amber' : 'badge-cyan'}`}>
                {metrics.latestRun.dry_run ? 'Dry-run' : 'Production run'}
              </span>
            </div>
          )}
        </div>

        {metrics.latestRun && (
          <div className="row" style={{ gap: 16, fontSize: 13, color: 'var(--text-secondary)' }}>
            <span>Nguồn kiểm tra: {metrics.latestRun.sources_checked}</span>
            <span>Nguồn lỗi: {metrics.latestRun.sources_failed}</span>
            <span>Bài mới: {metrics.latestRun.articles_new}</span>
            <span>Draft tạo/cập nhật: {metrics.latestRun.drafts_created}/{metrics.latestRun.drafts_updated}</span>
            <span>Telegram gửi: {metrics.latestRun.notifications_sent}</span>
          </div>
        )}
      </section>

      <section className="card stack">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0, fontSize: 16 }}>Hoạt động 7 ngày gần nhất (Giờ VN)</h2>
            <p className="page-subtitle">
              Số bản tin tạo mới, bản tin xác minh và thông báo đã gửi Telegram theo ngày Asia/Ho_Chi_Minh.
            </p>
          </div>
        </div>
        <OverviewSvgChart points={chartPoints} />
      </section>

      <section className="card stack">
        <div className="row-between">
          <div>
            <h2 style={{ margin: 0, fontSize: 16 }}>Ưu tiên cần duyệt</h2>
            <p className="page-subtitle">
              Top bản tin đang chờ biên tập viên rà soát theo điểm ưu tiên cao nhất.
            </p>
          </div>
          <Link to="/inbox" className="btn btn-sm">
            Mở Hộp tin <ArrowRight size={15} />
          </Link>
        </div>

        {metrics.priorityQueue.length === 0 ? (
          <div className="empty-state">
            Hiện chưa có bản tin nào đang chờ duyệt.
          </div>
        ) : (
          <div className="stack">
            {metrics.priorityQueue.map((item) => (
              <Link
                key={item.id}
                to={`/drafts/${item.id}`}
                className="card-elevated"
                style={{ textDecoration: 'none', color: 'inherit' }}
              >
                <div className="row-between">
                  <div className="row">
                    <ScoreBadge score={item.total_score} isBreaking={item.is_breaking} />
                    <VerificationBadge status={item.verification_status} />
                    <DraftStatusBadge status={item.status} />
                    <span className="badge badge-slate">{getTopicLabel(item.topic)}</span>
                  </div>
                  <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                    {formatRelativeMinutes(item.created_at)}
                  </span>
                </div>
                <div style={{ fontWeight: 600, marginTop: 8 }}>
                  {item.headline_vi || item.headline_en}
                </div>
              </Link>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
