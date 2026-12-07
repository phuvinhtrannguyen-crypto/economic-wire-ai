import { useCallback, useEffect, useMemo, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  AlertTriangle,
  Archive,
  ArrowLeft,
  BookOpen,
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  History,
  Plus,
  RefreshCw,
  Save,
  Send,
  ShieldAlert,
  Trash2,
  XCircle,
} from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import {
  ArticleMarkdown,
  countArticleUnits,
  formatReadTimeBadge,
} from '../components/ArticleMarkdown';
import { XPhotoStudio } from '../components/XPhotoStudio';
import {
  DraftStatusBadge,
  ScoreBadge,
  VerificationBadge,
} from '../components/StatusBadge';
import { useToast } from '../components/ToastProvider';
import { recordAdminAuditLog } from '../lib/audit';
import type { DraftRow, DraftStatus, EventRow } from '../types/database';
import { copyTextToClipboard } from '../utils/clipboard';
import {
  buildBilingualPost,
  canTransitionStatus,
  isOptimisticLockError,
  validateDraftEdits,
  type DraftEditableFields,
} from '../utils/draftValidation';
import {
  formatVnDateTime,
  getCountryBadgeLabel,
  getRiskFlagLabel,
  getTopicLabel,
  sanitizeExternalUrl,
  validatePublishedXUrl,
} from '../utils/formatters';
import { measureXWeightedLength } from '../utils/xLength';

interface DraftDetailPageProps {
  client: SupabaseClient;
  userId: string;
  onDataLoaded: () => void;
}

type PreviewTab = 'long' | 'en' | 'vi' | 'bilingual' | 'thread';

export function DraftDetailPage({ client, userId, onDataLoaded }: DraftDetailPageProps) {
  const { id } = useParams<{ id: string }>();
  const { showToast } = useToast();

  const [draft, setDraft] = useState<DraftRow | null>(null);
  const [eventRow, setEventRow] = useState<EventRow | null>(null);
  const [revisions, setRevisions] = useState<
    Pick<
      DraftRow,
      | 'id'
      | 'revision'
      | 'status'
      | 'verification_status'
      | 'total_score'
      | 'what_changed'
      | 'created_at'
    >[]
  >([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [postTab, setPostTab] = useState<PreviewTab>('long');
  const [editForm, setEditForm] = useState<DraftEditableFields>({
    headline_en: '',
    headline_vi: '',
    summary_vi: '',
    article_en: '',
    potential_impact_vi: '',
    post_en: '',
    post_vi: '',
    thread_en: [],
    thread_vi: [],
  });

  const [saving, setSaving] = useState(false);
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);

  const [manualModalOpen, setManualModalOpen] = useState(false);
  const [publishedXUrlInput, setPublishedXUrlInput] = useState('');
  const [publishedXUrlError, setPublishedXUrlError] = useState<string | null>(null);

  const syncFormFromDraft = (row: DraftRow) => {
    setEditForm({
      headline_en: row.headline_en ?? '',
      headline_vi: row.headline_vi ?? '',
      summary_vi: row.summary_vi ?? '',
      article_en: row.article_en ?? '',
      potential_impact_vi: row.potential_impact_vi ?? '',
      post_en: row.post_en ?? '',
      post_vi: row.post_vi ?? '',
      thread_en: Array.isArray(row.thread_en) ? row.thread_en : [],
      thread_vi: Array.isArray(row.thread_vi) ? row.thread_vi : [],
    });
    setPublishedXUrlInput(row.published_x_url ?? '');
  };

  const loadDraft = useCallback(async () => {
    if (!id) {
      setError('Thiếu mã bản tin (draft ID).');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    setConflictMessage(null);
    try {
      const { data, error: draftErr } = await client
        .from('drafts')
        .select('*')
        .eq('id', id)
        .maybeSingle();

      if (draftErr) throw new Error(draftErr.message);
      if (!data) throw new Error('Không tìm thấy bản tin yêu cầu.');

      const loaded = data as DraftRow;
      setDraft(loaded);
      syncFormFromDraft(loaded);

      if (loaded.event_id) {
        const [evRes, revRes] = await Promise.all([
          client.from('events').select('*').eq('id', loaded.event_id).maybeSingle(),
          client
            .from('drafts')
            .select(
              'id, revision, status, verification_status, total_score, what_changed, created_at',
            )
            .eq('event_id', loaded.event_id)
            .order('revision', { ascending: false }),
        ]);

        if (!evRes.error && evRes.data) {
          setEventRow(evRes.data as EventRow);
        }
        if (!revRes.error && revRes.data) {
          setRevisions(revRes.data as typeof revisions);
        }
      }
      onDataLoaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Lỗi tải chi tiết bản tin.');
    } finally {
      setLoading(false);
    }
  }, [client, id, onDataLoaded]);

  useEffect(() => {
    void loadDraft();
  }, [loadDraft]);

  const validation = useMemo(() => {
    if (!draft) return null;
    return validateDraftEdits(editForm, draft.verification_status);
  }, [draft, editForm]);

  const applyDraftPatch = async (
    patch: Record<string, unknown>,
    auditAction: string,
    auditDetails: Record<string, unknown>,
    successMsg: string,
  ): Promise<boolean> => {
    if (!draft) return false;
    setSaving(true);
    setConflictMessage(null);
    try {
      const { data, error: rpcError } = await client.rpc('update_draft_with_lock', {
        p_draft_id: draft.id,
        p_expected_version: draft.version_lock,
        p_patch: patch,
      });

      if (rpcError) {
        if (isOptimisticLockError(rpcError)) {
          setConflictMessage(
            `Xung đột phiên bản (version_lock=${draft.version_lock} đã cũ). Có người hoặc lượt chạy khác vừa cập nhật bản tin này. Hãy tải lại bản mới nhất.`,
          );
          return false;
        }
        throw new Error(rpcError.message);
      }

      const updated = data as DraftRow;
      setDraft(updated);
      syncFormFromDraft(updated);

      await recordAdminAuditLog(client, {
        actorId: userId,
        action: auditAction,
        entityType: 'draft',
        entityId: draft.id,
        details: {
          version_lock_before: draft.version_lock,
          version_lock_after: updated.version_lock,
          ...auditDetails,
        },
      });

      showToast(successMsg, 'success');
      return true;
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Không lưu được bản tin.', 'error');
      return false;
    } finally {
      setSaving(false);
    }
  };

  const handleSaveContent = async () => {
    if (!draft || !validation) return;
    if (!validation.canSave) {
      showToast(validation.errors[0] ?? 'Dữ liệu nhập chưa hợp lệ.', 'error');
      return;
    }

    const cleanThreadEn = editForm.thread_en.map((s) => s.trim()).filter(Boolean);
    const cleanThreadVi = editForm.thread_vi.map((s) => s.trim()).filter(Boolean);

    await applyDraftPatch(
      {
        headline_en: editForm.headline_en.trim(),
        headline_vi: editForm.headline_vi.trim(),
        summary_vi: editForm.summary_vi.trim(),
        article_en: editForm.article_en.trim(),
        potential_impact_vi: editForm.potential_impact_vi.trim(),
        post_en: editForm.post_en.trim(),
        post_vi: editForm.post_vi.trim(),
        thread_en: cleanThreadEn,
        thread_vi: cleanThreadVi,
      },
      'draft_edited',
      {
        post_en_weighted: validation.postEnLength.weightedLength,
        post_vi_weighted: validation.postViLength.weightedLength,
        warnings_count: validation.warnings.length,
      },
      'Đã lưu nội dung chỉnh sửa thành công.',
    );
  };

  const handleStatusChange = async (nextStatus: Exclude<DraftStatus, 'published_manual'>) => {
    if (!draft) return;
    if (!canTransitionStatus(draft.status, nextStatus)) {
      showToast('Bản tin đang ở trạng thái này rồi.', 'info');
      return;
    }

    const nowIso = new Date().toISOString();
    const patch: Record<string, unknown> = { status: nextStatus };
    if (nextStatus === 'approved') {
      patch.approved_by = userId;
      patch.approved_at = nowIso;
    }

    await applyDraftPatch(
      patch,
      `draft_${nextStatus}`,
      { previous_status: draft.status, new_status: nextStatus },
      nextStatus === 'approved'
        ? 'Đã duyệt bản tin.'
        : nextStatus === 'rejected'
          ? 'Đã từ chối bản tin.'
          : 'Đã lưu trữ bản tin.',
    );
  };

  const handleConfirmPublishedManual = async () => {
    if (!draft) return;
    const urlCheck = validatePublishedXUrl(publishedXUrlInput);
    if (!urlCheck.valid) {
      setPublishedXUrlError(urlCheck.error ?? 'URL bài X không hợp lệ.');
      return;
    }
    setPublishedXUrlError(null);

    if (!canTransitionStatus(draft.status, 'published_manual', { manualConfirmed: true })) {
      return;
    }

    const nowIso = new Date().toISOString();
    const ok = await applyDraftPatch(
      {
        status: 'published_manual',
        published_manual_at: nowIso,
        published_x_url: urlCheck.normalized ?? '',
      },
      'draft_published_manual',
      {
        previous_status: draft.status,
        published_x_url: urlCheck.normalized,
      },
      'Đã đánh dấu bản tin đã đăng X thủ công.',
    );

    if (ok) {
      setManualModalOpen(false);
    }
  };

  const updateThreadItem = (lang: 'en' | 'vi', index: number, value: string) => {
    setEditForm((prev) => {
      const key = lang === 'en' ? 'thread_en' : 'thread_vi';
      const next = [...prev[key]];
      next[index] = value;
      return { ...prev, [key]: next };
    });
  };

  const addThreadItem = (lang: 'en' | 'vi') => {
    setEditForm((prev) => {
      const key = lang === 'en' ? 'thread_en' : 'thread_vi';
      return { ...prev, [key]: [...prev[key], ''] };
    });
  };

  const removeThreadItem = (lang: 'en' | 'vi', index: number) => {
    setEditForm((prev) => {
      const key = lang === 'en' ? 'thread_en' : 'thread_vi';
      return { ...prev, [key]: prev[key].filter((_, idx) => idx !== index) };
    });
  };

  const handleCopy = async (text: string, label: string) => {
    if (!text.trim()) {
      showToast(`Chưa có nội dung ${label} để sao chép.`, 'info');
      return;
    }
    const ok = await copyTextToClipboard(text);
    showToast(
      ok ? `Đã sao chép ${label}.` : `Không thể sao chép ${label}.`,
      ok ? 'success' : 'error',
    );
  };

  if (loading) {
    return (
      <div className="stack">
        <div className="skeleton" style={{ height: 32, width: 220 }} />
        <div className="skeleton" style={{ height: 240 }} />
        <div className="skeleton" style={{ height: 320 }} />
      </div>
    );
  }

  if (error || !draft) {
    return (
      <div className="stack">
        <Link to="/inbox" className="btn btn-ghost btn-sm" style={{ alignSelf: 'flex-start' }}>
          <ArrowLeft size={16} /> Quay lại Hộp tin
        </Link>
        <div className="banner banner-error" role="alert">
          {error ?? 'Không tìm thấy bản tin.'}
        </div>
      </div>
    );
  }

  const bilingualText = buildBilingualPost(editForm.post_en, editForm.post_vi);
  const bilingualLength = measureXWeightedLength(bilingualText);
  const safePrimarySourceUrl = sanitizeExternalUrl(draft.primary_source_url);
  const safePublishedXUrl = sanitizeExternalUrl(draft.published_x_url);
  const articleUnits = countArticleUnits(draft.article_en, draft.article_language);
  const editUnits = countArticleUnits(editForm.article_en, draft.article_language);
  const primaryTitle = draft.headline_en || draft.headline_vi;
  const deckSubtitle =
    draft.headline_vi && draft.headline_vi !== primaryTitle ? draft.headline_vi : '';
  const xLongPostPayload = (editForm.article_en || draft.article_en || editForm.post_en).trim();
  const replySourcePayload = (
    draft.reply_source_text ||
    (safePrimarySourceUrl
      ? `Source: ${draft.primary_source_name || 'Official Wire'} — ${safePrimarySourceUrl}`
      : '')
  ).trim();

  const scoreBreakdown = draft.score_breakdown ?? {};
  const scoreComponents = [
    { label: 'Tác động kinh tế', val: scoreBreakdown.economic_impact ?? 0, max: 30 },
    { label: 'Độ tin cậy & bằng chứng', val: scoreBreakdown.reliability_evidence ?? 0, max: 30 },
    { label: 'Tính thời sự', val: scoreBreakdown.timeliness ?? 0, max: 20 },
    { label: 'Mức liên quan độc giả', val: scoreBreakdown.audience_relevance ?? 0, max: 10 },
    { label: 'Tính mới (Novelty)', val: scoreBreakdown.novelty ?? 0, max: 10 },
  ];

  return (
    <div className="stack">
      <div className="row-between">
        <Link to="/inbox" className="btn btn-ghost btn-sm">
          <ArrowLeft size={16} /> Quay lại Hộp tin
        </Link>
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void loadDraft()}
          disabled={loading || saving}
        >
          <RefreshCw size={16} /> Tải lại bản mới nhất
        </button>
      </div>

      {conflictMessage && (
        <div className="banner banner-error" role="alert">
          <AlertTriangle size={18} style={{ flexShrink: 0 }} />
          <div className="row-between" style={{ flex: 1 }}>
            <span>{conflictMessage}</span>
            <button type="button" className="btn btn-sm" onClick={() => void loadDraft()}>
              Tải lại ngay
            </button>
          </div>
        </div>
      )}

      {/* Header Bar & Quick Workflow Actions */}
      <section className="card stack">
        <div className="row">
          <span className="badge badge-emerald">
            {getCountryBadgeLabel(draft.region, draft.article_language)}
          </span>
          <ScoreBadge score={draft.total_score} isBreaking={draft.is_breaking} />
          <VerificationBadge status={draft.verification_status} />
          <DraftStatusBadge status={draft.status} />
          <span className="badge badge-slate">{getTopicLabel(draft.topic)}</span>
          <span className="badge badge-cyan mono">
            <BookOpen size={12} />{' '}
            {formatReadTimeBadge(articleUnits.count, draft.article_language, articleUnits.isChars)}
          </span>
        </div>

        <h1 className="reader-hero-title">{primaryTitle}</h1>
        {deckSubtitle && <h2 className="reader-hero-deck">{deckSubtitle}</h2>}

        <div className="row-between" style={{ fontSize: 12.5, color: 'var(--text-secondary)' }}>
          <div className="row">
            <span>
              Nguồn gốc:{' '}
              <strong style={{ color: '#e2e8f0' }}>
                {draft.primary_source_name || 'Primary Wire'}
              </strong>
            </span>
            {safePrimarySourceUrl && (
              <a
                href={safePrimarySourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="row"
                style={{ gap: 4 }}
              >
                Mở link gốc <ExternalLink size={13} />
              </a>
            )}
            <span>· Sự kiện: {formatVnDateTime(draft.event_at)}</span>
          </div>

          <div className="row">
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => void handleCopy(xLongPostPayload, 'X Premium Long-Post')}
            >
              <Copy size={14} /> Copy X Long-Post
            </button>
            <a
              href="https://x.com/compose/post"
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-sm"
            >
              Mở khung đăng X <ExternalLink size={13} />
            </a>
          </div>
        </div>

        {draft.published_manual_at && (
          <div className="banner banner-success">
            <CheckCircle2 size={18} style={{ flexShrink: 0 }} />
            <div>
              Đã đánh dấu đăng X thủ công lúc {formatVnDateTime(draft.published_manual_at)}.
              {safePublishedXUrl && (
                <>
                  {' '}
                  <a href={safePublishedXUrl} target="_blank" rel="noopener noreferrer">
                    Xem bài đã đăng trên X
                  </a>
                </>
              )}
            </div>
          </div>
        )}

        <div className="row" style={{ paddingTop: 6, borderTop: '1px solid var(--border-subtle)' }}>
          <button
            type="button"
            className="btn btn-success btn-sm"
            disabled={saving || draft.status === 'approved'}
            onClick={() => void handleStatusChange('approved')}
          >
            <Check size={15} /> Duyệt (Approved)
          </button>
          <button
            type="button"
            className="btn btn-danger btn-sm"
            disabled={saving || draft.status === 'rejected'}
            onClick={() => void handleStatusChange('rejected')}
          >
            <XCircle size={15} /> Từ chối (Rejected)
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            disabled={saving || draft.status === 'archived'}
            onClick={() => void handleStatusChange('archived')}
          >
            <Archive size={15} /> Lưu trữ (Archived)
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={saving}
            onClick={() => {
              setPublishedXUrlError(null);
              setManualModalOpen(true);
            }}
          >
            <Send size={15} /> Đánh dấu đã đăng X thủ công
          </button>
        </div>
      </section>

      <div className="grid-detail">
        {/* Left column: X Publishing Studio (Live X Preview + Real Photo Picker + Reply #1 Source) */}
        <div className="stack">
          <section className="card stack">
            <div className="row-between">
              <h2 style={{ margin: 0, fontSize: 16 }}>X Publishing Studio (X Premium)</h2>
              <span className="badge badge-cyan">Không gắn link ở bài chính để tối đa reach</span>
            </div>

            <div className="tab-bar" role="tablist" aria-label="Chế độ bài đăng X">
              <button
                type="button"
                role="tab"
                aria-selected={postTab === 'long'}
                className={`tab-btn ${postTab === 'long' ? 'active' : ''}`}
                onClick={() => setPostTab('long')}
              >
                ★ X Premium Long-Post
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={postTab === 'en'}
                className={`tab-btn ${postTab === 'en' ? 'active' : ''}`}
                onClick={() => setPostTab('en')}
              >
                Flash (&lt;280)
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={postTab === 'vi'}
                className={`tab-btn ${postTab === 'vi' ? 'active' : ''}`}
                onClick={() => setPostTab('vi')}
              >
                Góc nhìn 2
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={postTab === 'thread'}
                className={`tab-btn ${postTab === 'thread' ? 'active' : ''}`}
                onClick={() => setPostTab('thread')}
              >
                Thread ({editForm.thread_en.length})
              </button>
            </div>

            {postTab === 'long' && (
              <div className="stack">
                <div
                  className="card-elevated wrap-anywhere"
                  style={{
                    padding: '16px 18px',
                    background: '#050810',
                    borderRadius: 14,
                    border: '1px solid rgba(148, 163, 184, 0.24)',
                  }}
                >
                  <ArticleMarkdown
                    articleEn={xLongPostPayload}
                    fallbackSummary={draft.summary_vi}
                    fallbackClaims={draft.claims}
                  />
                </div>
                <div className="row-between">
                  <span className="mono badge badge-cyan">
                    {editUnits.isChars ? `${editUnits.count} ký tự` : `${editUnits.count} từ`} · X Premium
                  </span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void handleCopy(xLongPostPayload, 'bài X Premium Long-Post')}
                  >
                    <Copy size={15} /> 1. Copy Bài X Premium
                  </button>
                </div>
              </div>
            )}

            {postTab === 'en' && (
              <div className="stack">
                <pre
                  className="card-elevated wrap-anywhere"
                  style={{ margin: 0, whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 14 }}
                >
                  {editForm.post_en || 'Chưa có bài X tiếng Anh.'}
                </pre>
                <div className="row-between">
                  <span
                    className={`mono badge ${
                      validation?.postEnLength.exceedsLimit ? 'badge-rose' : 'badge-cyan'
                    }`}
                  >
                    {validation?.postEnLength.weightedLength ?? 0}/280 weighted
                  </span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void handleCopy(editForm.post_en, 'bài X Tiếng Anh')}
                  >
                    <Copy size={15} /> Copy bài Tiếng Anh
                  </button>
                </div>
              </div>
            )}

            {postTab === 'vi' && (
              <div className="stack">
                <pre
                  className="card-elevated wrap-anywhere"
                  style={{ margin: 0, whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 14 }}
                >
                  {editForm.post_vi || 'Chưa có bài X tiếng Việt.'}
                </pre>
                <div className="row-between">
                  <span
                    className={`mono badge ${
                      validation?.postViLength.exceedsLimit ? 'badge-rose' : 'badge-cyan'
                    }`}
                  >
                    {validation?.postViLength.weightedLength ?? 0}/280 weighted
                  </span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void handleCopy(editForm.post_vi, 'bài X Tiếng Việt')}
                  >
                    <Copy size={15} /> Copy bài Tiếng Việt
                  </button>
                </div>
              </div>
            )}

            {postTab === 'bilingual' && (
              <div className="stack">
                <pre
                  className="card-elevated wrap-anywhere"
                  style={{ margin: 0, whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 14 }}
                >
                  {bilingualText || 'Chưa có nội dung song ngữ.'}
                </pre>
                <div className="row-between">
                  <span
                    className={`mono badge ${
                      bilingualLength.exceedsLimit ? 'badge-amber' : 'badge-cyan'
                    }`}
                  >
                    {bilingualLength.weightedLength}/280 weighted (nếu đăng 1 post)
                  </span>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void handleCopy(bilingualText, 'bài Song ngữ')}
                  >
                    <Copy size={15} /> Copy Song ngữ
                  </button>
                </div>
              </div>
            )}

            {postTab === 'thread' && (
              <div className="stack">
                <div className="row-between">
                  <strong style={{ fontSize: 13 }}>Thread Tiếng Anh ({editForm.thread_en.length} phần)</strong>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() =>
                      void handleCopy(editForm.thread_en.join('\n\n---\n\n'), 'toàn bộ Thread EN')
                    }
                  >
                    <Copy size={14} /> Copy toàn bộ EN
                  </button>
                </div>
                {editForm.thread_en.length === 0 ? (
                  <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                    Chưa có Thread EN.
                  </p>
                ) : (
                  editForm.thread_en.map((part, idx) => {
                    const len = measureXWeightedLength(part);
                    return (
                      <div key={idx} className="card-elevated stack" style={{ gap: 8 }}>
                        <div className="row-between">
                          <span className="badge badge-slate">EN #{idx + 1}</span>
                          <span
                            className={`mono badge ${
                              len.exceedsLimit ? 'badge-rose' : 'badge-cyan'
                            }`}
                          >
                            {len.weightedLength}/280
                          </span>
                        </div>
                        <div className="wrap-anywhere" style={{ whiteSpace: 'pre-wrap', fontSize: 13 }}>
                          {part}
                        </div>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleCopy(part, `Thread EN #${idx + 1}`)}
                        >
                          <Copy size={14} /> Copy phần #{idx + 1}
                        </button>
                      </div>
                    );
                  })
                )}

                <div className="row-between" style={{ marginTop: 8 }}>
                  <strong style={{ fontSize: 13 }}>Thread Tiếng Việt ({editForm.thread_vi.length} phần)</strong>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() =>
                      void handleCopy(editForm.thread_vi.join('\n\n---\n\n'), 'toàn bộ Thread VI')
                    }
                  >
                    <Copy size={14} /> Copy toàn bộ VI
                  </button>
                </div>
                {editForm.thread_vi.length === 0 ? (
                  <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                    Chưa có Thread VI.
                  </p>
                ) : (
                  editForm.thread_vi.map((part, idx) => {
                    const len = measureXWeightedLength(part);
                    return (
                      <div key={idx} className="card-elevated stack" style={{ gap: 8 }}>
                        <div className="row-between">
                          <span className="badge badge-slate">VI #{idx + 1}</span>
                          <span
                            className={`mono badge ${
                              len.exceedsLimit ? 'badge-rose' : 'badge-cyan'
                            }`}
                          >
                            {len.weightedLength}/280
                          </span>
                        </div>
                        <div className="wrap-anywhere" style={{ whiteSpace: 'pre-wrap', fontSize: 13 }}>
                          {part}
                        </div>
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => void handleCopy(part, `Thread VI #${idx + 1}`)}
                        >
                          <Copy size={14} /> Copy phần #{idx + 1}
                        </button>
                      </div>
                    );
                  })
                )}
              </div>
            )}

            <div style={{ paddingTop: 10, borderTop: '1px solid var(--border-subtle)' }}>
              <XPhotoStudio
                client={client}
                draftId={draft.id}
                headline={primaryTitle}
                topic={draft.topic}
                region={draft.region}
                storagePath={draft.card_storage_path}
                sourceImageUrl={draft.source_image_url}
                suggestedImages={draft.suggested_images}
                imageSearchQueries={draft.image_search_queries}
                onSelectExternalPhoto={async (selectedUrl) => {
                  await applyDraftPatch(
                    { source_image_url: selectedUrl, card_storage_path: '' },
                    'draft_photo_selected',
                    { source_image_url: selectedUrl },
                    'Đã chọn ảnh thật làm thumbnail bài X.',
                  );
                }}
                onUploadedCustomPhoto={async (newPath) => {
                  await applyDraftPatch(
                    { card_storage_path: newPath },
                    'draft_custom_photo_uploaded',
                    { card_storage_path: newPath },
                    'Đã lưu ảnh đã dán/tải lên cho bài X.',
                  );
                }}
              />
            </div>

            {replySourcePayload && (
              <div
                className="card-elevated stack"
                style={{
                  gap: 8,
                  borderLeft: '3px solid var(--accent-emerald)',
                }}
              >
                <div className="row-between">
                  <strong style={{ fontSize: 12.5, color: '#6ee7b7' }}>
                    Reply #1 dưới bài X (Dán link nguồn vào bình luận đầu để không bị bóp reach)
                  </strong>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => void handleCopy(replySourcePayload, 'Reply #1 Link Nguồn')}
                  >
                    <Copy size={14} /> 3. Copy Reply Nguồn
                  </button>
                </div>
                <div className="mono wrap-anywhere" style={{ fontSize: 12.5, color: '#cbd5e1' }}>
                  {replySourcePayload}
                </div>
              </div>
            )}
          </section>

          <section className="card stack">
            <h2 style={{ margin: 0, fontSize: 16 }}>Phân rã điểm &amp; Rủi ro</h2>
            <div className="stack" style={{ gap: 10 }}>
              {scoreComponents.map((comp) => {
                const pct = Math.min(100, Math.round((comp.val / comp.max) * 100));
                return (
                  <div key={comp.label} className="stack" style={{ gap: 4 }}>
                    <div className="row-between" style={{ fontSize: 13 }}>
                      <span>{comp.label}</span>
                      <span className="mono">
                        {comp.val}/{comp.max}
                      </span>
                    </div>
                    <div className="score-bar-track">
                      <div className="score-bar-fill" style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>

            {draft.risk_flags && draft.risk_flags.length > 0 && (
              <div className="stack" style={{ gap: 6 }}>
                <strong style={{ fontSize: 13, color: '#FDA4AF' }}>Cảnh báo kiểm chứng (Risk Flags):</strong>
                <div className="row">
                  {draft.risk_flags.map((flag) => (
                    <span key={flag} className="badge badge-rose">
                      <ShieldAlert size={12} /> {getRiskFlagLabel(flag)}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {Array.isArray(scoreBreakdown.blocking_reasons) &&
              scoreBreakdown.blocking_reasons.length > 0 && (
                <div className="banner banner-warning" style={{ fontSize: 12 }}>
                  <div>
                    <strong>Lý do chặn tự động:</strong> {scoreBreakdown.blocking_reasons.join('; ')}
                  </div>
                </div>
              )}
          </section>
        </div>

        {/* Right column: Edit Form + Claims, Key Figures, Evidence, Revisions */}
        <div className="stack">
          <section className="card stack">
            <div className="row-between">
              <div>
                <h2 style={{ margin: 0, fontSize: 16 }}>Biên tập nội dung (Optimistic Lock)</h2>
                <p className="page-subtitle">
                  Đo độ dài X v3 realtime (URL=23, tiếng Việt dấu tổ hợp &amp; emoji=2). Không thể tự nâng trạng thái verification.
                </p>
              </div>
              <span className="badge badge-slate mono">version_lock: {draft.version_lock}</span>
            </div>

            {validation && validation.errors.length > 0 && (
              <div className="banner banner-error" role="alert">
                <div>
                  {validation.errors.map((msg, i) => (
                    <div key={i}>{msg}</div>
                  ))}
                </div>
              </div>
            )}

            {validation && validation.warnings.length > 0 && (
              <div className="banner banner-warning" role="status">
                <div>
                  {validation.warnings.map((msg, i) => (
                    <div key={i}>• {msg}</div>
                  ))}
                </div>
              </div>
            )}

            <label className="field">
              <span className="field-label">Tiêu đề chính Tiếng Anh (headline_en)</span>
              <input
                type="text"
                className="input"
                value={editForm.headline_en}
                onChange={(e) =>
                  setEditForm((prev) => ({ ...prev, headline_en: e.target.value }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Tiêu đề phụ / Deck Tiếng Anh (headline_vi)</span>
              <input
                type="text"
                className="input"
                value={editForm.headline_vi}
                onChange={(e) =>
                  setEditForm((prev) => ({ ...prev, headline_vi: e.target.value }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Tóm tắt điều hành Tiếng Anh (summary_vi)</span>
              <textarea
                className="textarea"
                value={editForm.summary_vi}
                onChange={(e) =>
                  setEditForm((prev) => ({ ...prev, summary_vi: e.target.value }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">
                <span>Bài báo chuyên sâu theo ngôn ngữ quốc gia (article_en)</span>
                <span className="mono badge badge-cyan">
                  {editUnits.isChars ? `${editUnits.count} chars` : `${editUnits.count} words`}
                </span>
              </span>
              <textarea
                className="textarea"
                style={{ minHeight: 260, lineHeight: 1.65 }}
                value={editForm.article_en}
                onChange={(e) =>
                  setEditForm((prev) => ({ ...prev, article_en: e.target.value }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Tác động thị trường tiềm năng (potential_impact_vi)</span>
              <textarea
                className="textarea"
                value={editForm.potential_impact_vi}
                onChange={(e) =>
                  setEditForm((prev) => ({ ...prev, potential_impact_vi: e.target.value }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">
                <span>Bài đăng X Tiếng Anh (post_en)</span>
                <span
                  className={`mono badge ${
                    validation?.postEnLength.exceedsLimit ? 'badge-rose' : 'badge-cyan'
                  }`}
                >
                  {validation?.postEnLength.weightedLength ?? 0} / 280
                </span>
              </span>
              <textarea
                className="textarea"
                value={editForm.post_en}
                onChange={(e) => setEditForm((prev) => ({ ...prev, post_en: e.target.value }))}
              />
            </label>

            <label className="field">
              <span className="field-label">
                <span>Bài đăng X Tiếng Việt (post_vi)</span>
                <span
                  className={`mono badge ${
                    validation?.postViLength.exceedsLimit ? 'badge-rose' : 'badge-cyan'
                  }`}
                >
                  {validation?.postViLength.weightedLength ?? 0} / 280
                </span>
              </span>
              <textarea
                className="textarea"
                value={editForm.post_vi}
                onChange={(e) => setEditForm((prev) => ({ ...prev, post_vi: e.target.value }))}
              />
            </label>

            <div className="stack">
              <div className="row-between">
                <span className="field-label">Thread Tiếng Anh (thread_en)</span>
                <button type="button" className="btn btn-sm" onClick={() => addThreadItem('en')}>
                  <Plus size={14} /> Thêm phần EN
                </button>
              </div>
              {editForm.thread_en.map((item, idx) => {
                const len = measureXWeightedLength(item);
                return (
                  <div key={idx} className="card-elevated stack" style={{ gap: 8 }}>
                    <div className="row-between">
                      <span className="mono" style={{ fontSize: 12 }}>
                        EN #{idx + 1} · {len.weightedLength}/280
                      </span>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        aria-label={`Xóa phần Thread EN ${idx + 1}`}
                        onClick={() => removeThreadItem('en', idx)}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                    <textarea
                      className="textarea"
                      value={item}
                      onChange={(e) => updateThreadItem('en', idx, e.target.value)}
                    />
                  </div>
                );
              })}
            </div>

            <div className="stack">
              <div className="row-between">
                <span className="field-label">Thread Tiếng Việt (thread_vi)</span>
                <button type="button" className="btn btn-sm" onClick={() => addThreadItem('vi')}>
                  <Plus size={14} /> Thêm phần VI
                </button>
              </div>
              {editForm.thread_vi.map((item, idx) => {
                const len = measureXWeightedLength(item);
                return (
                  <div key={idx} className="card-elevated stack" style={{ gap: 8 }}>
                    <div className="row-between">
                      <span className="mono" style={{ fontSize: 12 }}>
                        VI #{idx + 1} · {len.weightedLength}/280
                      </span>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        aria-label={`Xóa phần Thread VI ${idx + 1}`}
                        onClick={() => removeThreadItem('vi', idx)}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                    <textarea
                      className="textarea"
                      value={item}
                      onChange={(e) => updateThreadItem('vi', idx, e.target.value)}
                    />
                  </div>
                );
              })}
            </div>

            <button
              type="button"
              className="btn btn-primary btn-full"
              disabled={saving || !validation?.canSave}
              onClick={() => void handleSaveContent()}
            >
              <Save size={16} />
              {saving ? 'Đang lưu...' : 'Lưu chỉnh sửa'}
            </button>
          </section>

          <section className="card stack">
            <h2 style={{ margin: 0, fontSize: 16 }}>Số liệu chính (Key Figures)</h2>
            {!draft.key_figures || draft.key_figures.length === 0 ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                Chưa có số liệu định lượng trích xuất cho bản tin này.
              </p>
            ) : (
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Chỉ số</th>
                      <th>Giá trị</th>
                      <th>Loại</th>
                      <th>Kỳ</th>
                      <th>Bằng chứng</th>
                    </tr>
                  </thead>
                  <tbody>
                    {draft.key_figures.map((fig, idx) => (
                      <tr key={idx}>
                        <td>{fig.label}</td>
                        <td className="mono" style={{ fontWeight: 700, color: 'var(--accent-cyan)' }}>
                          {fig.value} {fig.unit ?? ''}
                        </td>
                        <td>
                          <span className="badge badge-slate">{fig.figure_kind ?? 'actual'}</span>
                        </td>
                        <td>{fig.period || '—'}</td>
                        <td className="mono">{(fig.evidence_ids ?? []).join(', ') || '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="card stack">
            <h2 style={{ margin: 0, fontSize: 16 }}>Luận điểm &amp; Bằng chứng (Claims &amp; Evidence)</h2>
            {draft.claims && draft.claims.length > 0 && (
              <div className="stack">
                {draft.claims.map((claim, idx) => (
                  <div key={idx} className="card-elevated stack" style={{ gap: 6 }}>
                    <div className="row-between">
                      <span className="badge badge-cyan">{claim.kind}</span>
                      <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                        Evidence: {(claim.evidence_ids ?? []).join(', ') || '—'}
                      </span>
                    </div>
                    <div style={{ fontSize: 14 }}>{claim.text}</div>
                  </div>
                ))}
              </div>
            )}

            {!draft.evidence_items || draft.evidence_items.length === 0 ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                Không có danh sách evidence_items chi tiết.
              </p>
            ) : (
              <div className="stack">
                {draft.evidence_items.map((ev, idx) => {
                  const safeUrl = sanitizeExternalUrl(ev.url);
                  return (
                    <div key={ev.evidence_id || idx} className="card-elevated stack" style={{ gap: 6 }}>
                      <div className="row-between">
                        <div className="row">
                          <span className="badge badge-slate mono">{ev.evidence_id}</span>
                          <strong>{ev.source_name || ev.source_id}</strong>
                          {ev.is_official_primary && (
                            <span className="badge badge-emerald">Chính thức</span>
                          )}
                        </div>
                        <span style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                          {formatVnDateTime(ev.published_at)}
                        </span>
                      </div>
                      <div style={{ fontSize: 14, fontWeight: 600 }}>{ev.title}</div>
                      {ev.excerpt && (
                        <p style={{ margin: 0, fontSize: 13, color: 'var(--text-secondary)' }}>
                          {ev.excerpt}
                        </p>
                      )}
                      {safeUrl && (
                        <a
                          href={safeUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="row wrap-anywhere"
                          style={{ fontSize: 12, gap: 4 }}
                        >
                          Mở nguồn gốc <ExternalLink size={12} /> ({safeUrl})
                        </a>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="card stack">
            <div className="row">
              <History size={18} color="#38BDF8" />
              <h2 style={{ margin: 0, fontSize: 16 }}>Lịch sử cập nhật sự kiện (Revisions)</h2>
            </div>

            {eventRow?.what_changed && (
              <div className="banner banner-info">
                <div>
                  <strong>Diễn biến mới nhất của Event:</strong> {eventRow.what_changed}
                </div>
              </div>
            )}

            {revisions.length === 0 ? (
              <p className="muted" style={{ margin: 0, fontSize: 13 }}>
                Bản tin hiện ở phiên bản đầu tiên (Revision #{draft.revision}).
              </p>
            ) : (
              <div className="stack">
                {revisions.map((rev) => (
                  <div key={rev.id} className="card-elevated row-between">
                    <div className="stack" style={{ gap: 4 }}>
                      <div className="row">
                        <span className="badge badge-cyan mono">Revision #{rev.revision}</span>
                        <DraftStatusBadge status={rev.status} />
                        <VerificationBadge status={rev.verification_status} />
                        <span className="mono" style={{ fontSize: 12 }}>
                          {rev.total_score}/100
                        </span>
                      </div>
                      {rev.what_changed && (
                        <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
                          Thay đổi: {rev.what_changed}
                        </div>
                      )}
                      <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                        {formatVnDateTime(rev.created_at)}
                      </div>
                    </div>

                    {rev.id !== draft.id && (
                      <Link to={`/drafts/${rev.id}`} className="btn btn-sm">
                        Xem
                      </Link>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      </div>

      {manualModalOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="manual-pub-title">
          <div className="modal-card">
            <h2 id="manual-pub-title" style={{ margin: 0, fontSize: 18 }}>
              Xác nhận đã đăng X thủ công
            </h2>
            <p style={{ margin: 0, fontSize: 13, color: 'var(--text-secondary)' }}>
              Dashboard KHÔNG tự động đăng lên X. Hãy tự copy nội dung và đăng trên ứng dụng/web X, sau đó xác nhận để ghi dấu <span className="mono">published_manual</span>.
            </p>

            <label className="field">
              <span className="field-label">URL bài đăng X (tùy chọn)</span>
              <input
                type="url"
                className="input"
                value={publishedXUrlInput}
                onChange={(e) => {
                  setPublishedXUrlInput(e.target.value);
                  setPublishedXUrlError(null);
                }}
                placeholder="https://x.com/yourhandle/status/1234567890"
              />
            </label>

            {publishedXUrlError && (
              <div className="banner banner-error" role="alert">
                {publishedXUrlError}
              </div>
            )}

            <div className="row" style={{ justifyContent: 'flex-end' }}>
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => setManualModalOpen(false)}
                disabled={saving}
              >
                Hủy
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => void handleConfirmPublishedManual()}
                disabled={saving}
              >
                <Check size={16} />
                {saving ? 'Đang lưu...' : 'Xác nhận đã đăng X thủ công'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
