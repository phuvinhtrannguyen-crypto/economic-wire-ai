import { useCallback, useEffect, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Copy,
  ExternalLink,
  Filter,
  RefreshCw,
  Search,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { countArticleUnits, formatReadTimeBadge } from '../components/ArticleMarkdown';
import { NewsCardImage } from '../components/NewsCardImage';
import {
  DraftStatusBadge,
  ScoreBadge,
  VerificationBadge,
} from '../components/StatusBadge';
import { useToast } from '../components/ToastProvider';
import type {
  DraftRow,
  DraftStatus,
  SourceRow,
  Topic,
  VerificationStatus,
} from '../types/database';
import { copyTextToClipboard } from '../utils/clipboard';
import {
  COUNTRY_DESKS,
  countIndependentSources,
  DRAFT_STATUS_LABELS,
  formatVnDateTime,
  getCountryBadgeLabel,
  getTopicLabel,
  sanitizeSearchQuery,
  TOPIC_LABELS,
  VERIFICATION_LABELS,
} from '../utils/formatters';

interface InboxPageProps {
  client: SupabaseClient;
  onDataLoaded: () => void;
}

const PAGE_SIZE = 12;

type TimeRangeOption = '24h' | '48h' | '7d' | '30d' | 'all';

function getTimeCutoffIso(range: TimeRangeOption): string | null {
  const now = Date.now();
  switch (range) {
    case '24h':
      return new Date(now - 24 * 3600_000).toISOString();
    case '48h':
      return new Date(now - 48 * 3600_000).toISOString();
    case '7d':
      return new Date(now - 7 * 86_400_000).toISOString();
    case '30d':
      return new Date(now - 30 * 86_400_000).toISOString();
    case 'all':
      return null;
  }
}

export function InboxPage({ client, onDataLoaded }: InboxPageProps) {
  const { showToast } = useToast();
  const [drafts, setDrafts] = useState<DraftRow[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [sources, setSources] = useState<Pick<SourceRow, 'id' | 'name'>[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [searchInput, setSearchInput] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [region, setRegion] = useState<string>('');
  const [regionCounts, setRegionCounts] = useState<Record<string, number>>({});
  const [topic, setTopic] = useState<'' | Topic>('');
  const [minScore, setMinScore] = useState<number>(0);
  const [timeRange, setTimeRange] = useState<TimeRangeOption>('all');
  const [sourceName, setSourceName] = useState('');
  const [verificationStatus, setVerificationStatus] = useState<'' | VerificationStatus>('');
  const [reviewStatus, setReviewStatus] = useState<'' | DraftStatus>('');
  const [sortBy, setSortBy] = useState<'score' | 'newest'>('score');
  const [page, setPage] = useState(1);

  useEffect(() => {
    let active = true;
    void (async () => {
      const [srcRes, regRes] = await Promise.all([
        client.from('sources').select('id, name').order('name', { ascending: true }),
        client.from('drafts').select('region'),
      ]);
      if (!active) return;
      if (srcRes.data) {
        setSources(srcRes.data as Pick<SourceRow, 'id' | 'name'>[]);
      }
      if (Array.isArray(regRes.data)) {
        const counts: Record<string, number> = {};
        for (const r of regRes.data as Array<{ region?: string }>) {
          const code = (r.region ?? 'GLOBAL').toUpperCase();
          counts[code] = (counts[code] ?? 0) + 1;
        }
        setRegionCounts(counts);
      }
    })();
    return () => {
      active = false;
    };
  }, [client]);

  const loadDrafts = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      let query = client.from('drafts').select('*', { count: 'exact' });

      if (region) query = query.eq('region', region);
      if (topic) query = query.eq('topic', topic);
      if (minScore > 0) query = query.gte('total_score', minScore);
      if (verificationStatus) query = query.eq('verification_status', verificationStatus);
      if (reviewStatus) query = query.eq('status', reviewStatus);
      if (sourceName) query = query.ilike('primary_source_name', `%${sanitizeSearchQuery(sourceName)}%`);

      const cutoff = getTimeCutoffIso(timeRange);
      if (cutoff) query = query.gte('created_at', cutoff);

      const safeSearch = sanitizeSearchQuery(appliedSearch);
      if (safeSearch) {
        query = query.or(
          `headline_en.ilike.%${safeSearch}%,headline_vi.ilike.%${safeSearch}%,summary_vi.ilike.%${safeSearch}%,article_en.ilike.%${safeSearch}%`,
        );
      }

      if (sortBy === 'score') {
        query = query
          .order('total_score', { ascending: false })
          .order('created_at', { ascending: false });
      } else {
        query = query.order('created_at', { ascending: false });
      }

      const from = (page - 1) * PAGE_SIZE;
      const to = from + PAGE_SIZE - 1;
      query = query.range(from, to);

      const { data, count, error: queryError } = await query;
      if (queryError) {
        throw new Error(queryError.message);
      }

      setDrafts((data ?? []) as DraftRow[]);
      setTotalCount(count ?? (data?.length ?? 0));
      onDataLoaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không tải được hộp tin.');
    } finally {
      setLoading(false);
    }
  }, [
    appliedSearch,
    client,
    minScore,
    onDataLoaded,
    page,
    region,
    reviewStatus,
    sortBy,
    sourceName,
    timeRange,
    topic,
    verificationStatus,
  ]);

  useEffect(() => {
    void loadDrafts();
  }, [loadDrafts]);

  const totalPages = Math.max(1, Math.ceil(totalCount / PAGE_SIZE));

  const handleApplySearch = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    setAppliedSearch(searchInput);
  };

  const handleCopyPost = async (text: string, label: string) => {
    if (!text.trim()) {
      showToast(`Bản tin chưa có nội dung ${label}.`, 'info');
      return;
    }
    const ok = await copyTextToClipboard(text);
    showToast(
      ok ? `Đã sao chép bài X (${label}).` : `Không sao chép được bài X (${label}).`,
      ok ? 'success' : 'error',
    );
  };

  const resetFilters = () => {
    setSearchInput('');
    setAppliedSearch('');
    setRegion('');
    setTopic('');
    setMinScore(0);
    setTimeRange('all');
    setSourceName('');
    setVerificationStatus('');
    setReviewStatus('');
    setSortBy('score');
    setPage(1);
  };

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">Hộp tin kinh tế</h1>
          <p className="page-subtitle">
            Lọc, kiểm tra bằng chứng và sao chép nội dung đăng X thủ công ({totalCount} bản tin).
          </p>
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void loadDrafts()}
          disabled={loading}
        >
          <RefreshCw size={16} />
          Làm mới
        </button>
      </div>

      <section className="card stack" aria-label="Chuyên mục quốc gia">
        <div className="row-between">
          <strong style={{ fontSize: 13.5, color: '#e2e8f0' }}>
            Chuyên mục Quốc gia &amp; Ngôn ngữ bản địa
          </strong>
          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            Mỗi quốc gia tự động biên tập bằng ngôn ngữ riêng để dễ kiểm duyệt
          </span>
        </div>

        <div className="tab-bar" role="tablist" aria-label="Lọc theo quốc gia">
          <button
            type="button"
            role="tab"
            aria-selected={region === ''}
            className={`tab-btn ${region === '' ? 'active' : ''}`}
            onClick={() => {
              setRegion('');
              setPage(1);
            }}
          >
            🌐 Tất cả quốc gia ({Object.values(regionCounts).reduce((a, b) => a + b, 0) || totalCount})
          </button>
          {COUNTRY_DESKS.map((desk) => {
            const c = regionCounts[desk.code] ?? 0;
            return (
              <button
                key={desk.code}
                type="button"
                role="tab"
                aria-selected={region === desk.code}
                className={`tab-btn ${region === desk.code ? 'active' : ''}`}
                onClick={() => {
                  setRegion(desk.code);
                  setPage(1);
                }}
              >
                {desk.flag} {desk.labelVi} · {desk.nativeLangLabel} ({c})
              </button>
            );
          })}
        </div>
      </section>

      <section className="card stack" aria-label="Bộ lọc hộp tin">
        <form className="row" onSubmit={handleApplySearch}>
          <div style={{ flex: '1 1 240px', minWidth: 0 }}>
            <input
              type="search"
              className="input"
              aria-label="Tìm tiêu đề hoặc tóm tắt"
              placeholder="Tìm tiêu đề EN/VI hoặc tóm tắt..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary">
            <Search size={16} /> Tìm kiếm
          </button>
          <button type="button" className="btn btn-ghost" onClick={resetFilters}>
            <Filter size={16} /> Xóa lọc
          </button>
        </form>

        <div className="grid-2" style={{ gap: 10 }}>
          <label className="field">
            <span className="field-label">Chủ đề (Topic)</span>
            <select
              className="select"
              value={topic}
              onChange={(e) => {
                setTopic(e.target.value as '' | Topic);
                setPage(1);
              }}
            >
              <option value="">Tất cả chủ đề</option>
              {Object.entries(TOPIC_LABELS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>

          <label className="field">
            <span className="field-label">Điểm tối thiểu</span>
            <select
              className="select"
              value={minScore}
              onChange={(e) => {
                setMinScore(Number(e.target.value));
                setPage(1);
              }}
            >
              <option value={0}>Tất cả điểm (0+)</option>
              <option value={50}>Từ 50+ (Dashboard)</option>
              <option value={70}>Từ 70+ (Đủ chuẩn Telegram)</option>
              <option value={90}>Từ 90+ (Breaking / Ưu tiên)</option>
            </select>
          </label>

          <label className="field">
            <span className="field-label">Khoảng thời gian</span>
            <select
              className="select"
              value={timeRange}
              onChange={(e) => {
                setTimeRange(e.target.value as TimeRangeOption);
                setPage(1);
              }}
            >
              <option value="all">Toàn bộ lịch sử</option>
              <option value="24h">24 giờ qua</option>
              <option value="48h">48 giờ qua</option>
              <option value="7d">7 ngày qua</option>
              <option value="30d">30 ngày qua</option>
            </select>
          </label>

          <label className="field">
            <span className="field-label">Nguồn chính</span>
            <select
              className="select"
              value={sourceName}
              onChange={(e) => {
                setSourceName(e.target.value);
                setPage(1);
              }}
            >
              <option value="">Tất cả nguồn</option>
              {sources.map((src) => (
                <option key={src.id} value={src.name}>
                  {src.name}
                </option>
              ))}
            </select>
          </label>

          <label className="field">
            <span className="field-label">Trạng thái xác minh</span>
            <select
              className="select"
              value={verificationStatus}
              onChange={(e) => {
                setVerificationStatus(e.target.value as '' | VerificationStatus);
                setPage(1);
              }}
            >
              <option value="">Tất cả</option>
              {Object.entries(VERIFICATION_LABELS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>

          <label className="field">
            <span className="field-label">Trạng thái duyệt</span>
            <select
              className="select"
              value={reviewStatus}
              onChange={(e) => {
                setReviewStatus(e.target.value as '' | DraftStatus);
                setPage(1);
              }}
            >
              <option value="">Tất cả</option>
              {Object.entries(DRAFT_STATUS_LABELS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="row-between">
          <div className="tab-bar" role="group" aria-label="Sắp xếp danh sách">
            <button
              type="button"
              className={`tab-btn ${sortBy === 'score' ? 'active' : ''}`}
              onClick={() => {
                setSortBy('score');
                setPage(1);
              }}
            >
              Ưu tiên điểm cao
            </button>
            <button
              type="button"
              className={`tab-btn ${sortBy === 'newest' ? 'active' : ''}`}
              onClick={() => {
                setSortBy('newest');
                setPage(1);
              }}
            >
              Mới nhất trước
            </button>
          </div>

          <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            Trang {page} / {totalPages}
          </span>
        </div>
      </section>

      {error && (
        <div className="banner banner-error" role="alert">
          Lỗi tải hộp tin: {error}
        </div>
      )}

      {loading ? (
        <div className="grid-2">
          {Array.from({ length: 4 }).map((_, idx) => (
            <div key={idx} className="card stack">
              <div className="skeleton" style={{ aspectRatio: '16/9' }} />
              <div className="skeleton" style={{ height: 20, width: '85%' }} />
              <div className="skeleton" style={{ height: 14, width: '65%' }} />
            </div>
          ))}
        </div>
      ) : drafts.length === 0 ? (
        <div className="empty-state">
          Không tìm thấy bản tin nào khớp bộ lọc hiện tại. Hãy nới lỏng điều kiện lọc hoặc chờ lượt chạy tiếp theo.
        </div>
      ) : (
        <div className="grid-2">
          {drafts.map((draft) => {
            const sourceGroups = countIndependentSources(draft.evidence_items);
            const units = countArticleUnits(draft.article_en, draft.article_language);
            const readBadge = formatReadTimeBadge(
              units.count,
              draft.article_language,
              units.isChars,
            );
            const primaryHeadline = draft.headline_en || draft.headline_vi;
            const secondaryDeck =
              draft.headline_vi && draft.headline_vi !== primaryHeadline
                ? draft.headline_vi
                : '';

            const realThumbUrl =
              draft.source_image_url || draft.suggested_images?.[0]?.url || null;
            const hookPreview =
              (draft.article_en || '').split('\n').find((l) => l.trim() && !l.startsWith('#')) ||
              draft.summary_vi;

            return (
              <article key={draft.id} className="card stack">
                <Link to={`/drafts/${draft.id}`} className="inbox-cover-link">
                  <NewsCardImage
                    client={client}
                    storagePath={draft.card_storage_path}
                    externalImageUrl={realThumbUrl}
                    altText={draft.card_alt_text}
                    draftId={draft.id}
                    compact
                  />
                </Link>

                <div className="row">
                  <span className="badge badge-emerald">
                    {getCountryBadgeLabel(draft.region, draft.article_language)}
                  </span>
                  <ScoreBadge score={draft.total_score} isBreaking={draft.is_breaking} />
                  <VerificationBadge status={draft.verification_status} />
                  <DraftStatusBadge status={draft.status} />
                  <span className="badge badge-slate">{getTopicLabel(draft.topic)}</span>
                  <span className="badge badge-cyan mono">
                    <BookOpen size={12} /> {readBadge}
                  </span>
                </div>

                <div className="stack" style={{ gap: 6 }}>
                  <h2 style={{ margin: 0, fontSize: 17, lineHeight: 1.35, fontWeight: 700 }}>
                    <Link
                      to={`/drafts/${draft.id}`}
                      style={{ color: 'var(--text-primary)', textDecoration: 'none' }}
                    >
                      {primaryHeadline}
                    </Link>
                  </h2>
                  {secondaryDeck && (
                    <div style={{ fontSize: 13.5, color: '#cbd5e1', lineHeight: 1.45 }}>
                      {secondaryDeck}
                    </div>
                  )}
                  <p
                    style={{
                      margin: '2px 0 0',
                      fontSize: 13,
                      color: 'var(--text-secondary)',
                      display: '-webkit-box',
                      WebkitLineClamp: 3,
                      WebkitBoxOrient: 'vertical',
                      overflow: 'hidden',
                    }}
                  >
                    {hookPreview}
                  </p>
                </div>

                <div
                  className="row-between"
                  style={{ fontSize: 12, color: 'var(--text-muted)' }}
                >
                  <span>
                    {draft.primary_source_name || 'Nguồn chính'} · {sourceGroups} nhóm nguồn độc lập
                  </span>
                  <span>{formatVnDateTime(draft.created_at)}</span>
                </div>

                <div className="row" style={{ marginTop: 'auto' }}>
                  <Link to={`/drafts/${draft.id}`} className="btn btn-primary btn-sm">
                    <BookOpen size={14} /> Mở X Studio <ExternalLink size={13} />
                  </Link>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() =>
                      void handleCopyPost(
                        draft.article_en || draft.post_en || draft.summary_vi,
                        'X Long-Post',
                      )
                    }
                  >
                    <Copy size={14} /> Copy X Long-Post
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => void handleCopyPost(draft.post_en, 'EN')}
                  >
                    <Copy size={14} /> Copy EN
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {totalPages > 1 && (
        <div className="row-between card">
          <button
            type="button"
            className="btn btn-sm"
            disabled={page <= 1 || loading}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
          >
            <ChevronLeft size={16} /> Trang trước
          </button>
          <span style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
            Trang {page} / {totalPages} (Tổng {totalCount})
          </span>
          <button
            type="button"
            className="btn btn-sm"
            disabled={page >= totalPages || loading}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
          >
            Trang sau <ChevronRight size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
