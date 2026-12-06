import { useCallback, useEffect, useMemo, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  AlertTriangle,
  ExternalLink,
  GitPullRequest,
  Radio,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { AuditStatusBadge, TrustTierBadge } from '../components/StatusBadge';
import { useToast } from '../components/ToastProvider';
import { recordAdminAuditLog } from '../lib/audit';
import type { AuditStatus, SourceRow, SourceType, TrustTier } from '../types/database';
import {
  COUNTRY_DESKS,
  formatVnDateTime,
  getCountryBadgeLabel,
  getTopicLabel,
  sanitizeExternalUrl,
  sanitizeLogText,
  SOURCE_TYPE_LABELS,
} from '../utils/formatters';

interface SourcesPageProps {
  client: SupabaseClient;
  userId: string;
  onDataLoaded: () => void;
}

export function SourcesPage({ client, userId, onDataLoaded }: SourcesPageProps) {
  const { showToast } = useToast();
  const [sources, setSources] = useState<SourceRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);

  const [searchText, setSearchText] = useState('');
  const [filterRegion, setFilterRegion] = useState<string>('');
  const [filterType, setFilterType] = useState<'' | SourceType>('');
  const [filterTier, setFilterTier] = useState<'' | TrustTier>('');
  const [filterAudit, setFilterAudit] = useState<'' | AuditStatus>('');
  const [onlyFailing, setOnlyFailing] = useState(false);

  const loadSources = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const { data, error: queryErr } = await client
        .from('sources')
        .select('*')
        .order('name', { ascending: true });
      if (queryErr) throw new Error(queryErr.message);

      setSources((data ?? []) as SourceRow[]);
      onDataLoaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không tải được danh sách nguồn tin.');
    } finally {
      setLoading(false);
    }
  }, [client, onDataLoaded]);

  useEffect(() => {
    void loadSources();
  }, [loadSources]);

  const handleToggleEnabled = async (source: SourceRow) => {
    const nextEnabled = !source.enabled;
    setUpdatingId(source.id);
    try {
      const { data, error: updErr } = await client
        .from('sources')
        .update({ enabled: nextEnabled })
        .eq('id', source.id)
        .select('*')
        .single();

      if (updErr) throw new Error(updErr.message);

      const updated = data as SourceRow;
      setSources((prev) => prev.map((s) => (s.id === source.id ? updated : s)));

      await recordAdminAuditLog(client, {
        actorId: userId,
        action: 'source_toggled',
        entityType: 'source',
        entityId: source.id,
        details: { enabled: nextEnabled, source_name: source.name },
      });

      showToast(
        `${source.name}: ${nextEnabled ? 'Đã bật' : 'Đã tắt'} cho lượt thu thập kế tiếp.`,
        'success',
      );
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Không cập nhật được trạng thái nguồn.',
        'error',
      );
    } finally {
      setUpdatingId(null);
    }
  };

  const filteredSources = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    return sources.filter((src) => {
      if (filterRegion && src.region.toUpperCase() !== filterRegion) return false;
      if (filterType && src.source_type !== filterType) return false;
      if (filterTier && src.trust_tier !== filterTier) return false;
      if (filterAudit && src.audit_status !== filterAudit) return false;
      if (onlyFailing && src.consecutive_failures <= 0 && !src.last_error) return false;
      if (
        q &&
        !src.name.toLowerCase().includes(q) &&
        !src.id.toLowerCase().includes(q) &&
        !src.url.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [filterAudit, filterRegion, filterTier, filterType, onlyFailing, searchText, sources]);

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">Nguồn tin đã kiểm duyệt</h1>
          <p className="page-subtitle">
            Bật/tắt nguồn tin cho lượt thu thập kế tiếp và theo dõi sức khỏe cào dữ liệu.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void loadSources()}
          disabled={loading}
        >
          <RefreshCw size={16} /> Làm mới
        </button>
      </div>

      <div className="banner banner-info">
        <GitPullRequest size={18} style={{ flexShrink: 0, marginTop: 2 }} />
        <div>
          <strong>Chính sách an toàn nguồn tin:</strong> Không cho phép thêm URL lạ chưa kiểm tra từ trình duyệt. Để thêm nguồn mới, hãy cập nhật <span className="mono">config/sources.yaml</span>, chạy <span className="mono">python scripts/check_sources.py</span> để audit SSRF/robots.txt/ToS và mở Pull Request.
        </div>
      </div>

      <section className="card stack">
        <div className="tab-bar" role="tablist" aria-label="Lọc nguồn theo quốc gia">
          <button
            type="button"
            role="tab"
            aria-selected={filterRegion === ''}
            className={`tab-btn ${filterRegion === '' ? 'active' : ''}`}
            onClick={() => setFilterRegion('')}
          >
            🌐 Tất cả ({sources.length})
          </button>
          {COUNTRY_DESKS.map((desk) => {
            const cnt = sources.filter((s) => s.region.toUpperCase() === desk.code).length;
            return (
              <button
                key={desk.code}
                type="button"
                role="tab"
                aria-selected={filterRegion === desk.code}
                className={`tab-btn ${filterRegion === desk.code ? 'active' : ''}`}
                onClick={() => setFilterRegion(desk.code)}
              >
                {desk.flag} {desk.labelVi} ({cnt})
              </button>
            );
          })}
        </div>

        <div className="grid-2" style={{ gap: 10 }}>
          <label className="field">
            <span className="field-label">Tìm tên hoặc ID nguồn</span>
            <input
              type="search"
              className="input"
              placeholder="Ví dụ: fed_press, bls, vneconomy..."
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
            />
          </label>

          <label className="field">
            <span className="field-label">Loại nguồn</span>
            <select
              className="select"
              value={filterType}
              onChange={(e) => setFilterType(e.target.value as '' | SourceType)}
            >
              <option value="">Tất cả loại nguồn</option>
              {Object.entries(SOURCE_TYPE_LABELS).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
          </label>

          <label className="field">
            <span className="field-label">Mức tin cậy (Trust tier)</span>
            <select
              className="select"
              value={filterTier}
              onChange={(e) => setFilterTier(e.target.value as '' | TrustTier)}
            >
              <option value="">Tất cả trust tier</option>
              <option value="official_primary">Nguồn chính thức</option>
              <option value="reputable_media">Báo chí uy tín</option>
              <option value="discovery_only">Chỉ phát hiện tin</option>
            </select>
          </label>

          <label className="field">
            <span className="field-label">Trạng thái Audit</span>
            <select
              className="select"
              value={filterAudit}
              onChange={(e) => setFilterAudit(e.target.value as '' | AuditStatus)}
            >
              <option value="">Tất cả trạng thái</option>
              <option value="passed">Đạt kiểm tra</option>
              <option value="pending">Chờ audit</option>
              <option value="failed">Lỗi audit</option>
              <option value="disabled">Đã tắt</option>
            </select>
          </label>
        </div>

        <div className="row-between">
          <button
            type="button"
            className="switch-btn"
            aria-pressed={onlyFailing}
            onClick={() => setOnlyFailing((v) => !v)}
          >
            <span className={`switch-track ${onlyFailing ? 'on' : ''}`}>
              <span className="switch-thumb" />
            </span>
            <span style={{ fontSize: 13 }}>Chỉ hiện nguồn đang lỗi</span>
          </button>

          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            Hiển thị {filteredSources.length} / {sources.length} nguồn
          </span>
        </div>
      </section>

      {error && (
        <div className="banner banner-error" role="alert">
          Lỗi tải nguồn tin: {error}
        </div>
      )}

      {loading ? (
        <div className="stack">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="card skeleton" style={{ height: 112 }} />
          ))}
        </div>
      ) : filteredSources.length === 0 ? (
        <div className="empty-state">
          Chưa có nguồn tin nào khớp bộ lọc trong bảng <span className="mono">sources</span>.
        </div>
      ) : (
        <div className="stack">
          {filteredSources.map((src) => {
            const safeUrl = sanitizeExternalUrl(src.url);
            const cleanErr = sanitizeLogText(src.last_error, 260);
            return (
              <article key={src.id} className="card stack">
                <div className="row-between">
                  <div className="stack" style={{ gap: 6, flex: '1 1 260px' }}>
                    <div className="row">
                      <Radio size={16} color={src.enabled ? '#10B981' : '#64748B'} />
                      <strong style={{ fontSize: 16 }}>{src.name}</strong>
                      <span className="badge badge-slate mono">{src.id}</span>
                    </div>

                    <div className="row">
                      <span className="badge badge-cyan">
                        {SOURCE_TYPE_LABELS[src.source_type] ?? src.source_type}
                      </span>
                      <TrustTierBadge tier={src.trust_tier} />
                      <AuditStatusBadge status={src.audit_status} />
                      <span className="badge badge-emerald">
                        {getCountryBadgeLabel(src.region, src.language)}
                      </span>
                    </div>
                  </div>

                  <button
                    type="button"
                    className="switch-btn"
                    role="switch"
                    aria-checked={src.enabled}
                    aria-label={`Bật hoặc tắt nguồn ${src.name}`}
                    disabled={updatingId === src.id}
                    onClick={() => void handleToggleEnabled(src)}
                  >
                    <span className={`switch-track ${src.enabled ? 'on' : ''}`}>
                      <span className="switch-thumb" />
                    </span>
                    <span style={{ fontSize: 13, fontWeight: 600 }}>
                      {src.enabled ? 'Đang bật' : 'Đang tắt'}
                    </span>
                  </button>
                </div>

                {Array.isArray(src.topics) && src.topics.length > 0 && (
                  <div className="row">
                    {src.topics.map((t) => (
                      <span key={t} className="badge badge-slate">
                        {getTopicLabel(t)}
                      </span>
                    ))}
                  </div>
                )}

                <div
                  className="row-between"
                  style={{ fontSize: 12, color: 'var(--text-secondary)' }}
                >
                  <span>Thành công gần nhất: {formatVnDateTime(src.last_success_at)}</span>
                  <span>
                    Lỗi liên tiếp:{' '}
                    <strong
                      className="mono"
                      style={{
                        color:
                          src.consecutive_failures > 0
                            ? 'var(--accent-rose)'
                            : 'var(--accent-emerald)',
                      }}
                    >
                      {src.consecutive_failures}
                    </strong>
                  </span>
                </div>

                {cleanErr && (
                  <div className="banner banner-error" style={{ fontSize: 12 }}>
                    <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                    <span className="wrap-anywhere">Lỗi gần nhất: {cleanErr}</span>
                  </div>
                )}

                {safeUrl && (
                  <div className="row-between" style={{ fontSize: 12 }}>
                    <a
                      href={safeUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="row wrap-anywhere"
                      style={{ gap: 4 }}
                    >
                      <ExternalLink size={13} /> {safeUrl}
                    </a>
                    {src.audit_status === 'passed' && (
                      <span className="row" style={{ gap: 4, color: 'var(--accent-emerald)' }}>
                        <ShieldCheck size={14} /> Đã audit an toàn
                      </span>
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
