import { describe, expect, it } from 'vitest';
import {
  X_MAX_WEIGHTED_LENGTH,
  X_URL_WEIGHTED_LENGTH,
  extractUrls,
  measureXWeightedLength,
  validateThreadParts,
} from '../utils/xLength';

describe('xLength (twitter-text v3)', () => {
  it('counts plain English ASCII characters with weight 1', () => {
    const text = 'Fed keeps rates unchanged at 4.25%-4.50% range.';
    const res = measureXWeightedLength(text);
    expect(res.weightedLength).toBe(text.length);
    expect(res.remaining).toBe(X_MAX_WEIGHTED_LENGTH - text.length);
    expect(res.isValid).toBe(true);
    expect(res.exceedsLimit).toBe(false);
  });

  it('flags English posts exceeding 280 weighted characters', () => {
    const over = 'A'.repeat(285);
    const res = measureXWeightedLength(over);
    expect(res.weightedLength).toBe(285);
    expect(res.isValid).toBe(false);
    expect(res.exceedsLimit).toBe(true);
    expect(res.overBy).toBe(5);
  });

  it('counts any HTTP/HTTPS URL as fixed 23 weighted chars and strips trailing punctuation', () => {
    const url =
      'https://www.federalreserve.gov/newsevents/pressreleases/monetary20261206a.htm?utm=ignored';
    const text = `FOMC statement: ${url}.`;
    const extracted = extractUrls(text);
    expect(extracted).toHaveLength(1);
    expect(extracted[0]?.url).toBe(url);

    const res = measureXWeightedLength(text);
    // "FOMC statement: " (16) + URL (23) + "." (1) = 40
    expect(res.weightedLength).toBe(16 + X_URL_WEIGHTED_LENGTH + 1);
    expect(res.urlCount).toBe(1);
  });

  it('counts multiple URLs in a single post accurately', () => {
    const text =
      'Sources: https://www.bls.gov/news.release/cpi.nr0.htm and https://www.federalreserve.gov/feeds/press_all.xml';
    const res = measureXWeightedLength(text);
    // "Sources: " (9) + URL (23) + " and " (5) + URL (23) = 60
    expect(res.urlCount).toBe(2);
    expect(res.weightedLength).toBe(9 + 23 + 5 + 23);
  });

  it('counts emoji and regional flag / ZWJ sequences as weight 2 each', () => {
    const res1 = measureXWeightedLength('🚨 CPI Alert 📈');
    // 🚨 (2) + " CPI Alert " (11) + 📈 (2) = 15
    expect(res1.weightedLength).toBe(15);

    const resFlag = measureXWeightedLength('🇻🇳 Vietnam GDP');
    // 🇻🇳 (2) + " Vietnam GDP" (12) = 14
    expect(resFlag.weightedLength).toBe(14);
  });

  it('weights Vietnamese U+1E00..U+1EFF characters as 2 and normalizes NFC vs NFD identically', () => {
    const nfc = 'Lạm phát CPI tháng 11 tăng 0.3%';
    const nfd = nfc.normalize('NFD');

    const resNfc = measureXWeightedLength(nfc);
    const resNfd = measureXWeightedLength(nfd);

    // Code length is 31; 'ạ' (U+1EA1) is weight 2, while 'á' and 'ă' are in U+0000..U+10FF (weight 1).
    expect(nfc.length).toBe(31);
    expect(resNfc.weightedLength).toBe(32);
    expect(resNfd.weightedLength).toBe(32);
  });

  it('computes weighted length for longer Vietnamese economic headlines accurately', () => {
    const headline = 'Việt Nam đặt mục tiêu tăng trưởng GDP...';
    const res = measureXWeightedLength(headline);
    // 'ệ' (U+1EC7), 'ặ' (U+1EB7), 'ụ' (U+1EE5), 'ở' (U+1EDF) => four U+1E00..U+1EFF chars => +4
    expect(res.weightedLength).toBe(headline.length + 4);
    expect(res.isValid).toBe(true);
  });

  it('validates thread parts individually', () => {
    const check = validateThreadParts([
      '1/ CPI rose 0.3% MoM in November.',
      '2/ ' + 'x'.repeat(280),
    ]);
    expect(check.allValid).toBe(false);
    expect(check.parts[0]?.length.isValid).toBe(true);
    expect(check.parts[1]?.length.isValid).toBe(false);
  });
});
