/**
 * X (Twitter) Weighted Length v3 calculator aligned with `twitter-text` v3.
 *
 * Rules:
 * - Normalize line breaks (\r\n -> \n) and apply Unicode NFC normalization.
 * - HTTP/HTTPS URLs count as fixed 23 weighted characters regardless of length.
 * - Emoji sequences count as weight 2 per emoji unit.
 * - Code points in twitter-text v3 weight-1 ranges:
 *   - U+0000..U+10FF (Basic Latin, Latin-1, Latin Extended-A/B, etc.) => 1
 *   - U+2000..U+200D => 1
 *   - U+2010..U+201F => 1
 *   - U+2032..U+2037 => 1
 * - All other characters (including Vietnamese precomposed Latin Extended Additional
 *   U+1E00..U+1EFF, CJK, general symbols outside the ranges above) => 2.
 * - Standard single-post limit = 280.
 */

export const X_MAX_WEIGHTED_LENGTH = 280;
export const X_URL_WEIGHTED_LENGTH = 23;

export interface XLengthResult {
  weightedLength: number;
  maxWeightedLength: number;
  remaining: number;
  isValid: boolean;
  exceedsLimit: boolean;
  overBy: number;
  urlCount: number;
  urls: string[];
}

const URL_CANDIDATE_RE = /https?:\/\/[^\s<>"'{}|\\^`[\]]+/gi;

const EMOJI_SEQUENCE_RE =
  /\p{Regional_Indicator}{2}|[0-9#*]\uFE0F?\u20E3|\p{Extended_Pictographic}(?:\uFE0F|\p{Emoji_Modifier})?(?:\u200D\p{Extended_Pictographic}(?:\uFE0F|\p{Emoji_Modifier})?)*(?:\uFE0F)?/gu;

function trimTrailingUrlPunctuation(rawUrl: string): string {
  let trimmed = rawUrl;
  while (trimmed.length > 0) {
    const last = trimmed[trimmed.length - 1];
    if (!last) break;
    if (last === ')' || last === ']') {
      const openChar = last === ')' ? '(' : '[';
      const openCount = trimmed.split(openChar).length - 1;
      const closeCount = trimmed.split(last).length - 1;
      if (closeCount > openCount) {
        trimmed = trimmed.slice(0, -1);
        continue;
      }
      break;
    }
    if (/[.,;:!?'"]/.test(last)) {
      trimmed = trimmed.slice(0, -1);
      continue;
    }
    break;
  }
  return trimmed;
}

export function extractUrls(text: string): Array<{ url: string; start: number; end: number }> {
  const matches: Array<{ url: string; start: number; end: number }> = [];
  URL_CANDIDATE_RE.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = URL_CANDIDATE_RE.exec(text)) !== null) {
    const candidate = match[0];
    const clean = trimTrailingUrlPunctuation(candidate);
    if (clean.length > 'https://'.length) {
      matches.push({
        url: clean,
        start: match.index,
        end: match.index + clean.length,
      });
    }
  }
  return matches;
}

export function getCodePointWeight(cp: number): 1 | 2 {
  // Vietnamese U+1E00..U+1EFF explicitly falls outside U+0000..U+10FF => weight 2
  if (cp >= 0x1e00 && cp <= 0x1eff) {
    return 2;
  }
  if (
    (cp >= 0x0000 && cp <= 0x10ff) ||
    (cp >= 0x2000 && cp <= 0x200d) ||
    (cp >= 0x2010 && cp <= 0x201f) ||
    (cp >= 0x2032 && cp <= 0x2037)
  ) {
    return 1;
  }
  return 2;
}

function measureNonUrlSegment(segment: string): number {
  if (!segment) return 0;

  let weight = 0;
  let cursor = 0;
  EMOJI_SEQUENCE_RE.lastIndex = 0;

  let emojiMatch: RegExpExecArray | null;
  while ((emojiMatch = EMOJI_SEQUENCE_RE.exec(segment)) !== null) {
    if (emojiMatch.index > cursor) {
      const plain = segment.slice(cursor, emojiMatch.index);
      for (const ch of plain) {
        const cp = ch.codePointAt(0);
        if (cp !== undefined) {
          weight += getCodePointWeight(cp);
        }
      }
    }
    // Each emoji unit has weight 2 in twitter-text v3
    weight += 2;
    cursor = emojiMatch.index + emojiMatch[0].length;
  }

  if (cursor < segment.length) {
    const tail = segment.slice(cursor);
    for (const ch of tail) {
      const cp = ch.codePointAt(0);
      if (cp !== undefined) {
        weight += getCodePointWeight(cp);
      }
    }
  }

  return weight;
}

export function measureXWeightedLength(rawText: string): XLengthResult {
  const normalized = rawText.replace(/\r\n?/g, '\n').normalize('NFC');
  if (!normalized) {
    return {
      weightedLength: 0,
      maxWeightedLength: X_MAX_WEIGHTED_LENGTH,
      remaining: X_MAX_WEIGHTED_LENGTH,
      isValid: true,
      exceedsLimit: false,
      overBy: 0,
      urlCount: 0,
      urls: [],
    };
  }

  const urlSpans = extractUrls(normalized);
  let weightedLength = 0;
  let cursor = 0;

  for (const span of urlSpans) {
    if (span.start > cursor) {
      weightedLength += measureNonUrlSegment(normalized.slice(cursor, span.start));
    }
    weightedLength += X_URL_WEIGHTED_LENGTH;
    cursor = span.end;
  }

  if (cursor < normalized.length) {
    weightedLength += measureNonUrlSegment(normalized.slice(cursor));
  }

  const remaining = X_MAX_WEIGHTED_LENGTH - weightedLength;
  const exceedsLimit = weightedLength > X_MAX_WEIGHTED_LENGTH;

  return {
    weightedLength,
    maxWeightedLength: X_MAX_WEIGHTED_LENGTH,
    remaining,
    isValid: !exceedsLimit,
    exceedsLimit,
    overBy: exceedsLimit ? weightedLength - X_MAX_WEIGHTED_LENGTH : 0,
    urlCount: urlSpans.length,
    urls: urlSpans.map((u) => u.url),
  };
}

export interface ThreadPartCheck {
  index: number;
  text: string;
  length: XLengthResult;
}

export function validateThreadParts(parts: string[]): {
  allValid: boolean;
  parts: ThreadPartCheck[];
} {
  const checked = parts.map((text, index) => ({
    index,
    text,
    length: measureXWeightedLength(text),
  }));
  return {
    allValid: checked.every((item) => item.length.isValid),
    parts: checked,
  };
}
