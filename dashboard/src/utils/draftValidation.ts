import type { DraftStatus, VerificationStatus } from '../types/database';
import { measureXWeightedLength, validateThreadParts } from './xLength';

export interface DraftEditableFields {
  headline_en: string;
  headline_vi: string;
  summary_vi: string;
  article_en: string;
  potential_impact_vi: string;
  post_en: string;
  post_vi: string;
  thread_en: string[];
  thread_vi: string[];
}

export interface DraftValidationSummary {
  errors: string[];
  warnings: string[];
  canSave: boolean;
  postEnLength: ReturnType<typeof measureXWeightedLength>;
  postViLength: ReturnType<typeof measureXWeightedLength>;
  threadEnChecks: ReturnType<typeof validateThreadParts>;
  threadViChecks: ReturnType<typeof validateThreadParts>;
}

/**
 * Re-run client-side length & consistency checks whenever admin edits a draft.
 * Note: Dashboard edits NEVER elevate verification_status to 'verified'.
 */
export function validateDraftEdits(
  fields: DraftEditableFields,
  verificationStatus: VerificationStatus,
): DraftValidationSummary {
  const errors: string[] = [];
  const warnings: string[] = [];

  if (!fields.headline_en.trim()) {
    errors.push('Tiêu đề tiếng Anh (headline_en) không được để trống.');
  }
  if (!fields.headline_vi.trim()) {
    errors.push('Tiêu đề tiếng Việt (headline_vi) không được để trống.');
  }
  if (!fields.summary_vi.trim()) {
    errors.push('Tóm tắt tiếng Việt (summary_vi) không được để trống.');
  }

  const postEnLength = measureXWeightedLength(fields.post_en);
  const postViLength = measureXWeightedLength(fields.post_vi);
  const threadEnChecks = validateThreadParts(fields.thread_en);
  const threadViChecks = validateThreadParts(fields.thread_vi);

  if (postEnLength.exceedsLimit) {
    warnings.push(
      `Bài X tiếng Anh vượt giới hạn ${postEnLength.maxWeightedLength} ký tự X (${postEnLength.weightedLength}/${postEnLength.maxWeightedLength}). Hãy rút gọn hoặc chuyển sang Thread.`,
    );
  }
  if (postViLength.exceedsLimit) {
    warnings.push(
      `Bài X tiếng Việt vượt giới hạn ${postViLength.maxWeightedLength} ký tự X (${postViLength.weightedLength}/${postViLength.maxWeightedLength}). Hãy rút gọn hoặc chuyển sang Thread.`,
    );
  }

  for (const part of threadEnChecks.parts) {
    if (part.length.exceedsLimit) {
      warnings.push(
        `Thread EN phần #${part.index + 1} vượt 280 ký tự X (${part.length.weightedLength}/280).`,
      );
    }
  }
  for (const part of threadViChecks.parts) {
    if (part.length.exceedsLimit) {
      warnings.push(
        `Thread VI phần #${part.index + 1} vượt 280 ký tự X (${part.length.weightedLength}/280).`,
      );
    }
  }

  if (verificationStatus !== 'verified') {
    warnings.push(
      'Bản tin chưa đạt trạng thái "Đã xác minh". Chỉnh sửa trên Dashboard không tự động nâng verification_status.',
    );
  }

  return {
    errors,
    warnings,
    canSave: errors.length === 0,
    postEnLength,
    postViLength,
    threadEnChecks,
    threadViChecks,
  };
}

/**
 * Guard transition to published_manual: requires explicit confirmation and optional valid X URL.
 * Never performs any X API request.
 */
export function canTransitionStatus(
  currentStatus: DraftStatus,
  nextStatus: DraftStatus,
  options: { manualConfirmed?: boolean } = {},
): boolean {
  if (nextStatus === 'published_manual') {
    return options.manualConfirmed === true;
  }
  if (currentStatus === nextStatus) {
    return false;
  }
  return true;
}

export function buildBilingualPost(postEn: string, postVi: string): string {
  const en = postEn.trim();
  const vi = postVi.trim();
  if (en && vi) return `${en}\n\n---\n\n${vi}`;
  return en || vi;
}

export function isOptimisticLockError(error: { code?: string; message?: string } | null): boolean {
  if (!error) return false;
  if (error.code === '40001') return true;
  const msg = (error.message ?? '').toLowerCase();
  return (
    msg.includes('version_lock') ||
    msg.includes('optimistic lock') ||
    msg.includes('is stale')
  );
}
