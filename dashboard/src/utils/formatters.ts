import type {
  AuditStatus,
  DraftStatus,
  EvidenceItem,
  NotificationStatus,
  RunStatus,
  SourceType,
  Topic,
  TrustTier,
  VerificationStatus,
} from '../types/database';

export const VN_TIMEZONE = 'Asia/Ho_Chi_Minh';

const VN_DATE_TIME_FORMATTER = new Intl.DateTimeFormat('vi-VN', {
  timeZone: VN_TIMEZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

const VN_SHORT_TIME_FORMATTER = new Intl.DateTimeFormat('vi-VN', {
  timeZone: VN_TIMEZONE,
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
});

const VN_DAY_KEY_FORMATTER = new Intl.DateTimeFormat('en-CA', {
  timeZone: VN_TIMEZONE,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const VN_DAY_LABEL_FORMATTER = new Intl.DateTimeFormat('vi-VN', {
  timeZone: VN_TIMEZONE,
  day: '2-digit',
  month: '2-digit',
});

export function formatVnDateTime(value: string | Date | null | undefined): string {
  if (!value) return 'Chưa có';
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return 'Không hợp lệ';
  return `${VN_DATE_TIME_FORMATTER.format(date)} (VN)`;
}

export function formatVnShortTime(value: string | Date | null | undefined): string {
  if (!value) return '—';
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return VN_SHORT_TIME_FORMATTER.format(date);
}

export function toVnDayKey(value: string | Date): string {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return VN_DAY_KEY_FORMATTER.format(date);
}

export function toVnDayLabel(value: string | Date): string {
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return VN_DAY_LABEL_FORMATTER.format(date);
}

export function formatRelativeMinutes(value: string | Date | null | undefined): string {
  if (!value) return 'Chưa có';
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return 'Không hợp lệ';
  const diffMs = Date.now() - date.getTime();
  const diffMins = Math.floor(diffMs / 60_000);
  if (diffMins < 1) return 'Vừa xong';
  if (diffMins < 60) return `${diffMins} phút trước`;
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24) return `${diffHours} giờ trước`;
  const diffDays = Math.floor(diffHours / 24);
  return `${diffDays} ngày trước`;
}

export function formatDurationSeconds(
  startedAt: string | null | undefined,
  finishedAt: string | null | undefined,
): string {
  if (!startedAt || !finishedAt) return 'Đang chạy / chưa xong';
  const start = new Date(startedAt).getTime();
  const end = new Date(finishedAt).getTime();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '—';
  const secs = Math.round((end - start) / 1000);
  if (secs < 60) return `${secs} giây`;
  const mins = Math.floor(secs / 60);
  const rem = secs % 60;
  return `${mins}p ${rem}s`;
}

export const TOPIC_LABELS: Record<Topic, string> = {
  monetary_policy: 'Chính sách tiền tệ',
  inflation: 'Lạm phát',
  jobs: 'Việc làm',
  gdp: 'Tăng trưởng GDP',
  fx: 'Tỷ giá & Ngoại hối',
  gold: 'Vàng',
  equities: 'Chứng khoán',
  crypto: 'Crypto & Tài sản số',
  trade: 'Thương mại & Thuế quan',
  corporate: 'Doanh nghiệp',
  other: 'Khác',
};

export const VERIFICATION_LABELS: Record<VerificationStatus, string> = {
  verified: 'Đã xác minh',
  needs_review: 'Cần kiểm tra',
  conflicting: 'Nguồn mâu thuẫn',
  unverified: 'Chưa xác minh',
};

export const DRAFT_STATUS_LABELS: Record<DraftStatus, string> = {
  new: 'Mới',
  needs_review: 'Cần duyệt',
  ready: 'Sẵn sàng',
  approved: 'Đã duyệt',
  rejected: 'Từ chối',
  published_manual: 'Đã đăng X (thủ công)',
  archived: 'Đã lưu trữ',
};

export const TRUST_TIER_LABELS: Record<TrustTier, string> = {
  official_primary: 'Nguồn chính thức',
  reputable_media: 'Báo chí uy tín',
  discovery_only: 'Chỉ phát hiện tin',
};

export const SOURCE_TYPE_LABELS: Record<SourceType, string> = {
  rss: 'RSS Feed',
  official_api: 'API chính thức',
  gdelt: 'GDELT',
  permitted_web: 'Web được phép',
};

export const AUDIT_STATUS_LABELS: Record<AuditStatus, string> = {
  passed: 'Đạt kiểm tra',
  pending: 'Chờ audit',
  failed: 'Lỗi audit',
  disabled: 'Đã tắt',
};

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  running: 'Đang chạy',
  succeeded: 'Thành công',
  partial: 'Hoàn thành một phần',
  failed: 'Thất bại',
};

export const NOTIFICATION_STATUS_LABELS: Record<NotificationStatus, string> = {
  pending: 'Chờ gửi',
  leased: 'Đang xử lý',
  sent: 'Đã gửi',
  failed: 'Thất bại',
  delivery_unknown: 'Không rõ trạng thái gửi',
  skipped: 'Đã bỏ qua',
  cancelled: 'Đã hủy',
};

export const RISK_FLAG_LABELS: Record<string, string> = {
  unverified_claim: 'Nhận định chưa đủ xác minh',
  missing_evidence: 'Thiếu bằng chứng gốc',
  conflicting_sources: 'Số liệu / nguồn mâu thuẫn',
  missing_timestamp: 'Thiếu thời gian đáng tin cậy',
  invalid_url: 'URL không hợp lệ',
  length_violation: 'Vượt giới hạn độ dài X',
  hallucinated_figure: 'Số liệu chưa khớp bằng chứng',
  prompt_injection_detected: 'Cảnh báo prompt injection từ nguồn',
  discovery_only_source: 'Chỉ có nguồn discovery',
  stale_news: 'Tin cũ ngoài cửa sổ mới',
};

export interface CountryDeskMeta {
  code: string;
  flag: string;
  labelVi: string;
  nativeLangLabel: string;
  langCode: string;
}

export const COUNTRY_DESKS: readonly CountryDeskMeta[] = [
  { code: 'VN', flag: '🇻🇳', labelVi: 'Việt Nam', nativeLangLabel: 'Tiếng Việt', langCode: 'vi' },
  { code: 'US', flag: '🇺🇸', labelVi: 'Mỹ (US)', nativeLangLabel: 'English', langCode: 'en' },
  { code: 'JP', flag: '🇯🇵', labelVi: 'Nhật Bản', nativeLangLabel: '日本語', langCode: 'ja' },
  { code: 'EU', flag: '🇪🇺', labelVi: 'Châu Âu (EU)', nativeLangLabel: 'English', langCode: 'en' },
  { code: 'UK', flag: '🇬🇧', labelVi: 'Anh (UK)', nativeLangLabel: 'English', langCode: 'en' },
  { code: 'GLOBAL', flag: '🌍', labelVi: 'Quốc tế', nativeLangLabel: 'English', langCode: 'en' },
];

export function getCountryDeskMeta(region: string | null | undefined): CountryDeskMeta {
  const norm = (region ?? 'GLOBAL').trim().toUpperCase() || 'GLOBAL';
  return (
    COUNTRY_DESKS.find((d) => d.code === norm) ?? {
      code: norm,
      flag: '🌐',
      labelVi: norm,
      nativeLangLabel: 'English',
      langCode: 'en',
    }
  );
}

export function getCountryBadgeLabel(
  region: string | null | undefined,
  articleLanguage?: string | null,
): string {
  const meta = getCountryDeskMeta(region);
  const lang = (articleLanguage ?? meta.langCode).toLowerCase();
  const langDisplay =
    lang === 'vi'
      ? 'Tiếng Việt'
      : lang === 'ja'
        ? '日本語'
        : meta.nativeLangLabel;
  return `${meta.flag} ${meta.labelVi} · ${langDisplay}`;
}

export function getTopicLabel(topic: string): string {
  return TOPIC_LABELS[topic as Topic] ?? topic;
}

export function getRiskFlagLabel(flag: string): string {
  return RISK_FLAG_LABELS[flag] ?? flag;
}

/**
 * Validate and sanitize external HTTP(S) URLs to prevent XSS (javascript:, data:, vbscript:, etc.).
 */
export function sanitizeExternalUrl(rawUrl: string | null | undefined): string | null {
  if (!rawUrl) return null;
  const trimmed = rawUrl.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null;
    }
    return parsed.toString();
  } catch {
    return null;
  }
}

/**
 * Validate optional X post URL entered manually by the admin when marking published_manual.
 */
export function validatePublishedXUrl(rawUrl: string): {
  valid: boolean;
  normalized: string | null;
  error?: string;
} {
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return { valid: true, normalized: null };
  }
  const safe = sanitizeExternalUrl(trimmed);
  if (!safe) {
    return {
      valid: false,
      normalized: null,
      error: 'URL bài X phải là đường dẫn https:// hoặc http:// hợp lệ.',
    };
  }
  try {
    const parsed = new URL(safe);
    const host = parsed.hostname.toLowerCase();
    const isXHost =
      host === 'x.com' ||
      host.endsWith('.x.com') ||
      host === 'twitter.com' ||
      host.endsWith('.twitter.com');
    if (!isXHost) {
      return {
        valid: false,
        normalized: null,
        error: 'Link bài đăng X phải thuộc tên miền x.com hoặc twitter.com.',
      };
    }
    return { valid: true, normalized: safe };
  } catch {
    return {
      valid: false,
      normalized: null,
      error: 'URL bài X không hợp lệ.',
    };
  }
}

/**
 * Sanitize untrusted error/log text from external sources for safe plain-text rendering.
 * Strips ASCII control characters and truncates excessive length.
 */
export function sanitizeLogText(rawText: string | null | undefined, maxLength = 280): string {
  if (!rawText) return '';
  let cleaned = '';
  for (const ch of rawText) {
    const code = ch.codePointAt(0) ?? 0;
    if (code === 0x09 || code === 0x0a || code === 0x0d || (code >= 0x20 && code !== 0x7f)) {
      cleaned += ch;
    }
  }
  cleaned = cleaned.replace(/\s+/g, ' ').trim();
  if (cleaned.length > maxLength) {
    return `${cleaned.slice(0, maxLength - 1)}…`;
  }
  return cleaned;
}

/**
 * Escape special PostgREST `.or()` / `ilike` filter characters from search text.
 */
export function sanitizeSearchQuery(rawQuery: string): string {
  return rawQuery.replace(/[,().%*_\\]/g, ' ').replace(/\s+/g, ' ').trim();
}

export function countIndependentSources(
  evidenceItems: EvidenceItem[] | null | undefined,
): number {
  if (!Array.isArray(evidenceItems) || evidenceItems.length === 0) return 0;
  const groups = new Set<string>();
  for (const item of evidenceItems) {
    const key = item.independent_group_key || item.source_id || item.url;
    if (key) groups.add(key);
  }
  return groups.size;
}

export function extractTokenUsageTotal(tokenUsage: Record<string, unknown> | null | undefined): number {
  if (!tokenUsage || typeof tokenUsage !== 'object') return 0;
  const numeric = (key: string): number => {
    const val = tokenUsage[key];
    return typeof val === 'number' && Number.isFinite(val) && val > 0 ? val : 0;
  };
  const total = numeric('total_tokens') || numeric('totalTokenCount');
  if (total > 0) return total;

  const input =
    numeric('prompt_tokens') || numeric('input_tokens') || numeric('prompt_token_count');
  const output =
    numeric('candidates_tokens') ||
    numeric('output_tokens') ||
    numeric('candidates_token_count');
  return input + output;
}

export function formatNumberVi(value: number): string {
  return new Intl.NumberFormat('vi-VN').format(value);
}
