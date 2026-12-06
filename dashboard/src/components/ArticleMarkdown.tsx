import type { ReactNode } from 'react';
import type { ClaimItem } from '../types/database';

const CJK_RE = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]/;

export function isCjkText(text: string | null | undefined, lang?: string | null): boolean {
  const code = (lang ?? '').trim().toLowerCase();
  if (code === 'ja' || code === 'zh' || code === 'ko') return true;
  return Boolean(text && CJK_RE.test(text));
}

export function countArticleUnits(
  text: string | null | undefined,
  articleLanguage?: string | null,
): { count: number; isChars: boolean } {
  if (!text) return { count: 0, isChars: false };
  const cleaned = text
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*/g, '')
    .trim();
  if (!cleaned) return { count: 0, isChars: false };
  if (isCjkText(cleaned, articleLanguage)) {
    const chars = cleaned.replace(/\s+/g, '').length;
    return { count: chars, isChars: true };
  }
  return { count: cleaned.split(/\s+/).filter(Boolean).length, isChars: false };
}

export function countArticleWords(text: string | null | undefined): number {
  return countArticleUnits(text).count;
}

export function formatReadTimeBadge(
  wordOrCharCount: number,
  articleLanguage?: string | null,
  isChars = false,
): string {
  const lang = (articleLanguage ?? 'en').trim().toLowerCase();
  if (wordOrCharCount <= 0) {
    return lang === 'vi' ? 'Bản tin nhanh' : lang === 'ja' ? '速報ブリーフ' : 'Quick Brief';
  }
  if (isChars || lang === 'ja') {
    const mins = Math.max(1, Math.round(wordOrCharCount / 550));
    return `読了 ${mins}分 · ${wordOrCharCount}文字`;
  }
  const mins = Math.max(1, Math.round(wordOrCharCount / 220));
  if (lang === 'vi') {
    return `${mins} phút đọc · ${wordOrCharCount} từ`;
  }
  return `${mins} min read · ${wordOrCharCount} words`;
}

function renderInlineBold(text: string): ReactNode[] {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((segment, idx) => {
    if (segment.startsWith('**') && segment.endsWith('**') && segment.length > 4) {
      return (
        <strong key={idx} className="reader-strong">
          {segment.slice(2, -2)}
        </strong>
      );
    }
    return <span key={idx}>{segment}</span>;
  });
}

interface ArticleMarkdownProps {
  articleEn: string | null | undefined;
  fallbackSummary?: string;
  fallbackClaims?: ClaimItem[];
}

/**
 * Safe, zero-XSS editorial Markdown renderer using pure React elements.
 */
export function ArticleMarkdown({
  articleEn,
  fallbackSummary = '',
  fallbackClaims = [],
}: ArticleMarkdownProps) {
  const raw = (articleEn ?? '').trim();

  if (!raw) {
    return (
      <div className="reader-prose">
        {fallbackSummary && <p className="reader-lead">{fallbackSummary}</p>}
        {fallbackClaims.length > 0 && (
          <>
            <h2 className="reader-h2">Verified Key Points</h2>
            <ul className="reader-list">
              {fallbackClaims.map((claim, idx) => (
                <li key={idx}>{claim.text}</li>
              ))}
            </ul>
          </>
        )}
      </div>
    );
  }

  const lines = raw.replace(/\r\n/g, '\n').split('\n');
  const blocks: ReactNode[] = [];
  let paragraphBuf: string[] = [];
  let listBuf: { ordered: boolean; items: string[] } | null = null;
  let quoteBuf: string[] = [];
  let isFirstParagraph = true;

  const flushParagraph = (keySeed: number) => {
    if (paragraphBuf.length === 0) return;
    const joined = paragraphBuf.join(' ').trim();
    paragraphBuf = [];
    if (!joined) return;
    const cls = isFirstParagraph ? 'reader-lead' : 'reader-p';
    isFirstParagraph = false;
    blocks.push(
      <p key={`p-${keySeed}`} className={cls}>
        {renderInlineBold(joined)}
      </p>,
    );
  };

  const flushList = (keySeed: number) => {
    if (!listBuf || listBuf.items.length === 0) {
      listBuf = null;
      return;
    }
    const items = listBuf.items;
    const ordered = listBuf.ordered;
    listBuf = null;
    if (ordered) {
      blocks.push(
        <ol key={`ol-${keySeed}`} className="reader-list">
          {items.map((item, idx) => (
            <li key={idx}>{renderInlineBold(item)}</li>
          ))}
        </ol>,
      );
    } else {
      blocks.push(
        <ul key={`ul-${keySeed}`} className="reader-list">
          {items.map((item, idx) => (
            <li key={idx}>{renderInlineBold(item)}</li>
          ))}
        </ul>,
      );
    }
  };

  const flushQuote = (keySeed: number) => {
    if (quoteBuf.length === 0) return;
    const joined = quoteBuf.join(' ').trim();
    quoteBuf = [];
    if (!joined) return;
    blocks.push(
      <blockquote key={`q-${keySeed}`} className="reader-quote">
        {renderInlineBold(joined)}
      </blockquote>,
    );
  };

  lines.forEach((rawLine, index) => {
    const line = rawLine.trim();

    if (!line) {
      flushParagraph(index);
      flushList(index);
      flushQuote(index);
      return;
    }

    if (line.startsWith('### ')) {
      flushParagraph(index);
      flushList(index);
      flushQuote(index);
      blocks.push(
        <h3 key={`h3-${index}`} className="reader-h3">
          {renderInlineBold(line.slice(4).trim())}
        </h3>,
      );
      return;
    }

    if (line.startsWith('## ') || line.startsWith('# ')) {
      flushParagraph(index);
      flushList(index);
      flushQuote(index);
      const headingText = line.replace(/^#{1,2}\s+/, '').trim();
      blocks.push(
        <h2 key={`h2-${index}`} className="reader-h2">
          {renderInlineBold(headingText)}
        </h2>,
      );
      return;
    }

    if (line.startsWith('> ')) {
      flushParagraph(index);
      flushList(index);
      quoteBuf.push(line.slice(2).trim());
      return;
    }

    const bulletMatch = /^[-*•]\s+(.+)$/.exec(line);
    if (bulletMatch) {
      flushParagraph(index);
      flushQuote(index);
      if (!listBuf || listBuf.ordered) {
        flushList(index);
        listBuf = { ordered: false, items: [] };
      }
      listBuf.items.push(bulletMatch[1] ?? '');
      return;
    }

    const orderedMatch = /^\d+\.\s+(.+)$/.exec(line);
    if (orderedMatch) {
      flushParagraph(index);
      flushQuote(index);
      if (!listBuf || !listBuf.ordered) {
        flushList(index);
        listBuf = { ordered: true, items: [] };
      }
      listBuf.items.push(orderedMatch[1] ?? '');
      return;
    }

    flushList(index);
    flushQuote(index);
    paragraphBuf.push(line);
  });

  flushParagraph(lines.length + 1);
  flushList(lines.length + 2);
  flushQuote(lines.length + 3);

  return <div className="reader-prose">{blocks}</div>;
}
