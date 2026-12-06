import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  canTransitionStatus,
  isOptimisticLockError,
  validateDraftEdits,
} from '../utils/draftValidation';
import {
  formatVnDateTime,
  sanitizeExternalUrl,
  sanitizeLogText,
  sanitizeSearchQuery,
  toVnDayKey,
  validatePublishedXUrl,
} from '../utils/formatters';

describe('formatters & timezone (Asia/Ho_Chi_Minh)', () => {
  it('converts UTC timestamp to Asia/Ho_Chi_Minh date/time properly', () => {
    // 2026-12-06T20:15:00Z is 2026-12-07 03:15:00 in Asia/Ho_Chi_Minh (UTC+7)
    const utc = '2026-12-06T20:15:00Z';
    expect(toVnDayKey(utc)).toBe('2026-12-07');
    const formatted = formatVnDateTime(utc);
    expect(formatted).toContain('07/12/2026');
    expect(formatted).toContain('03:15:00');
  });
});

describe('XSS & URL sanitization', () => {
  it('blocks javascript:, data:, vbscript: URLs and preserves valid http(s) URLs', () => {
    expect(sanitizeExternalUrl('javascript:alert(1)')).toBeNull();
    expect(sanitizeExternalUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(sanitizeExternalUrl('vbscript:msgbox(1)')).toBeNull();
    expect(sanitizeExternalUrl('')).toBeNull();
    expect(sanitizeExternalUrl('https://www.bls.gov/cpi/')).toBe('https://www.bls.gov/cpi/');
  });

  it('sanitizes untrusted log text by stripping control characters and truncating', () => {
    const dirty = 'Error\x00\x07 fetching\n\nfeed ' + 'x'.repeat(300);
    const clean = sanitizeLogText(dirty, 50);
    expect(clean.length).toBeLessThanOrEqual(50);
    expect(clean).not.toContain('\x00');
    expect(clean).not.toContain('\x07');
  });

  it('sanitizes PostgREST search query characters', () => {
    expect(sanitizeSearchQuery('CPI, (2026). %_*\\')).toBe('CPI 2026');
  });
});

describe('Draft validation & state transition guards', () => {
  it('validates published_x_url strictly for manual X publish', () => {
    expect(validatePublishedXUrl('')).toEqual({ valid: true, normalized: null });
    expect(validatePublishedXUrl('https://x.com/ewire/status/123456')).toEqual({
      valid: true,
      normalized: 'https://x.com/ewire/status/123456',
    });
    expect(validatePublishedXUrl('https://evil.example.com/status/1').valid).toBe(false);
    expect(validatePublishedXUrl('javascript:alert(1)').valid).toBe(false);
  });

  it('requires manualConfirmed=true for published_manual transition', () => {
    expect(canTransitionStatus('approved', 'published_manual')).toBe(false);
    expect(
      canTransitionStatus('approved', 'published_manual', { manualConfirmed: true }),
    ).toBe(true);
    expect(canTransitionStatus('approved', 'approved')).toBe(false);
  });

  it('re-validates edited draft content and detects optimistic lock errors', () => {
    const res = validateDraftEdits(
      {
        headline_en: 'US CPI rises 0.3%',
        headline_vi: 'CPI Mỹ tăng 0.3%',
        summary_vi: 'Chỉ số giá tiêu dùng tăng nhẹ.',
        article_en: 'Detailed macroeconomic feature body in English. '.repeat(60),
        potential_impact_vi: 'Fed có thể giữ nguyên lãi suất.',
        post_en: 'X'.repeat(290),
        post_vi: 'Bài ngắn',
        thread_en: [],
        thread_vi: [],
      },
      'needs_review',
    );
    expect(res.canSave).toBe(true);
    expect(res.postEnLength.exceedsLimit).toBe(true);
    expect(res.warnings.length).toBeGreaterThanOrEqual(2);

    expect(isOptimisticLockError({ code: '40001', message: 'conflict' })).toBe(true);
    expect(isOptimisticLockError({ message: 'version_lock is stale' })).toBe(true);
    expect(isOptimisticLockError({ code: '23505', message: 'unique violation' })).toBe(false);
  });

  it('contains zero dangerouslySetInnerHTML or X API / forbidden secret references in src/', () => {
    const currentDir = path.dirname(fileURLToPath(import.meta.url));
    const srcRoot = path.resolve(currentDir, '..');
    const files: string[] = [];
    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          if (entry.name !== '__tests__') walk(full);
        } else if (/\.(ts|tsx)$/.test(entry.name)) {
          files.push(full);
        }
      }
    };
    walk(srcRoot);

    for (const file of files) {
      const text = fs.readFileSync(file, 'utf8');
      expect(text).not.toContain('dangerouslySetInnerHTML');
      expect(text).not.toContain('api.twitter.com');
      expect(text).not.toContain('api.x.com');
    }
  });
});
