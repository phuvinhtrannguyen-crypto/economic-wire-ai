import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import {
  Check,
  ClipboardCopy,
  Download,
  ExternalLink,
  ImagePlus,
  Search,
  Sparkles,
  Upload,
} from 'lucide-react';
import { getNewsCardSignedUrl } from '../lib/signedUrlCache';
import type { SuggestedImageItem } from '../types/database';
import { sanitizeExternalUrl } from '../utils/formatters';
import { useToast } from './ToastProvider';

interface XPhotoStudioProps {
  client: SupabaseClient;
  draftId: string;
  headline: string;
  topic: string;
  region?: string;
  storagePath: string | null;
  sourceImageUrl?: string | null;
  suggestedImages?: SuggestedImageItem[];
  imageSearchQueries?: string[];
  onSelectExternalPhoto: (url: string) => Promise<void>;
  onUploadedCustomPhoto: (newStoragePath: string) => Promise<void>;
}

function buildGoogleImagesUrl(query: string): string {
  return `https://www.google.com/search?tbm=isch&tbs=isz:l,iar:w&q=${encodeURIComponent(query.trim())}`;
}

export function XPhotoStudio({
  client,
  draftId,
  headline,
  topic,
  region = 'GLOBAL',
  storagePath,
  sourceImageUrl,
  suggestedImages = [],
  imageSearchQueries = [],
  onSelectExternalPhoto,
  onUploadedCustomPhoto,
}: XPhotoStudioProps) {
  const { showToast } = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [signedCustomUrl, setSignedCustomUrl] = useState<string | null>(null);
  const [localObjectUrl, setLocalObjectUrl] = useState<string | null>(null);
  const [showLowerThird, setShowLowerThird] = useState(false);
  const [busyCopy, setBusyCopy] = useState(false);
  const [uploading, setUploading] = useState(false);

  const isCustomStorage = Boolean(storagePath && storagePath.includes('custom-'));

  useEffect(() => {
    let active = true;
    if (!storagePath) {
      setSignedCustomUrl(null);
      return;
    }
    void (async () => {
      const res = await getNewsCardSignedUrl(client, storagePath, false);
      if (active && res.url) {
        setSignedCustomUrl(res.url);
      }
    })();
    return () => {
      active = false;
    };
  }, [client, storagePath]);

  useEffect(() => {
    return () => {
      if (localObjectUrl) URL.revokeObjectURL(localObjectUrl);
    };
  }, [localObjectUrl]);

  const activePhotoUrl = useMemo(() => {
    if (localObjectUrl) return localObjectUrl;
    if (isCustomStorage && signedCustomUrl) return signedCustomUrl;
    const safeSrc = sanitizeExternalUrl(sourceImageUrl);
    if (safeSrc) return safeSrc;
    for (const item of suggestedImages) {
      const safeSug = sanitizeExternalUrl(item.url);
      if (safeSug) return safeSug;
    }
    return signedCustomUrl;
  }, [isCustomStorage, localObjectUrl, signedCustomUrl, sourceImageUrl, suggestedImages]);

  const effectiveQueries = useMemo(() => {
    const clean = imageSearchQueries.map((q) => q.trim()).filter(Boolean);
    if (clean.length > 0) return clean.slice(0, 3);
    const shortHead = headline.split(/\s+/).slice(0, 7).join(' ');
    return [
      `${shortHead} press photo`,
      `${region} ${topic.replace(/_/g, ' ')} financial news`,
    ].filter((q) => q.trim().length > 4);
  }, [headline, imageSearchQueries, region, topic]);

  const uploadPastedOrSelectedBlob = useCallback(
    async (blob: Blob) => {
      const previewUrl = URL.createObjectURL(blob);
      setLocalObjectUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return previewUrl;
      });

      setUploading(true);
      try {
        const ext = blob.type === 'image/jpeg' ? 'jpg' : blob.type === 'image/webp' ? 'webp' : 'png';
        const customPath = `${draftId}/custom-${Date.now()}.${ext}`;
        const { error: upErr } = await client.storage.from('news-cards').upload(customPath, blob, {
          contentType: blob.type || 'image/png',
          upsert: true,
        });
        if (upErr) {
          showToast(
            `Đã gắn ảnh tạm để copy ngay (lưu Storage lỗi: ${upErr.message}).`,
            'info',
          );
          return;
        }
        await onUploadedCustomPhoto(customPath);
        showToast('Đã dán & lưu ảnh thật cho bài đăng X!', 'success');
      } finally {
        setUploading(false);
      }
    },
    [client.storage, draftId, onUploadedCustomPhoto, showToast],
  );

  // Global Ctrl+V listener so pasting an image copied from Google Images works anywhere on the page
  useEffect(() => {
    const handleWindowPaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of Array.from(items)) {
        if (item.type.startsWith('image/')) {
          const file = item.getAsFile();
          if (file) {
            e.preventDefault();
            void uploadPastedOrSelectedBlob(file);
            return;
          }
        }
      }
    };
    window.addEventListener('paste', handleWindowPaste);
    return () => window.removeEventListener('paste', handleWindowPaste);
  }, [uploadPastedOrSelectedBlob]);

  const renderPhotoToPngBlob = async (imgUrl: string): Promise<Blob> => {
    const resp = await fetch(imgUrl, { mode: 'cors' });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const srcBlob = await resp.blob();
    const bmpUrl = URL.createObjectURL(srcBlob);

    try {
      const img = await new Promise<HTMLImageElement>((resolve, reject) => {
        const el = new Image();
        el.onload = () => resolve(el);
        el.onerror = () => reject(new Error('Không đọc được dữ liệu ảnh.'));
        el.src = bmpUrl;
      });

      const targetW = Math.min(1600, Math.max(960, img.naturalWidth || 1280));
      const targetH = showLowerThird
        ? Math.round((targetW * 9) / 16)
        : Math.round((targetW * (img.naturalHeight || 720)) / (img.naturalWidth || 1280));

      const canvas = document.createElement('canvas');
      canvas.width = targetW;
      canvas.height = targetH;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Canvas 2D unavailable');

      // Cover crop cleanly
      const scale = Math.max(targetW / img.naturalWidth, targetH / img.naturalHeight);
      const drawW = img.naturalWidth * scale;
      const drawH = img.naturalHeight * scale;
      const dx = (targetW - drawW) / 2;
      const dy = (targetH - drawH) / 2;
      ctx.drawImage(img, dx, dy, drawW, drawH);

      if (showLowerThird && headline.trim()) {
        const gradH = Math.round(targetH * 0.34);
        const grad = ctx.createLinearGradient(0, targetH - gradH, 0, targetH);
        grad.addColorStop(0, 'rgba(5, 9, 18, 0)');
        grad.addColorStop(0.55, 'rgba(5, 9, 18, 0.76)');
        grad.addColorStop(1, 'rgba(5, 9, 18, 0.94)');
        ctx.fillStyle = grad;
        ctx.fillRect(0, targetH - gradH, targetW, gradH);

        const padX = Math.round(targetW * 0.042);
        const fontSize = Math.round(targetW * 0.028);
        ctx.font = `700 ${fontSize}px "Be Vietnam Pro", system-ui, sans-serif`;
        ctx.fillStyle = '#F8FAFC';
        const shortText =
          headline.length > 92 ? `${headline.slice(0, 90).trim()}…` : headline.trim();
        ctx.fillText(shortText, padX, targetH - Math.round(targetH * 0.065), targetW - padX * 2);
      }

      return await new Promise<Blob>((resolve, reject) => {
        canvas.toBlob(
          (b) => (b ? resolve(b) : reject(new Error('Không xuất được PNG'))),
          'image/png',
        );
      });
    } finally {
      URL.revokeObjectURL(bmpUrl);
    }
  };

  const handleCopyImageClipboard = async () => {
    if (!activePhotoUrl) {
      showToast('Hãy chọn 1 ảnh gợi ý hoặc dán Ctrl+V ảnh từ Google trước.', 'info');
      return;
    }
    setBusyCopy(true);
    try {
      const pngBlob = await renderPhotoToPngBlob(activePhotoUrl);
      if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
        await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob })]);
        showToast('Đã copy ảnh vào Clipboard — sang X bấm Ctrl+V là dán ngay!', 'success');
      } else {
        throw new Error('Trình duyệt không hỗ trợ ClipboardItem');
      }
    } catch {
      showToast(
        'Nguồn ảnh gốc chặn CORS trực tiếp — hãy chuột phải vào ảnh bên trái chọn "Copy image", hoặc bấm Ctrl+V dán lại vào đây.',
        'info',
      );
    } finally {
      setBusyCopy(false);
    }
  };

  const handleDownloadPhoto = async () => {
    if (!activePhotoUrl) return;
    setBusyCopy(true);
    try {
      const pngBlob = await renderPhotoToPngBlob(activePhotoUrl);
      const dlUrl = URL.createObjectURL(pngBlob);
      const a = document.createElement('a');
      a.href = dlUrl;
      a.download = `x-photo-${draftId.slice(0, 8)}.png`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(dlUrl);
      showToast('Đã tải ảnh về máy.', 'success');
    } catch {
      window.open(activePhotoUrl, '_blank', 'noopener,noreferrer');
    } finally {
      setBusyCopy(false);
    }
  };

  return (
    <div className="stack" style={{ gap: 14 }}>
      {/* Live Photo Frame inside X Preview */}
      <div
        style={{
          position: 'relative',
          aspectRatio: '16 / 9',
          borderRadius: 14,
          overflow: 'hidden',
          background: '#090f1d',
          border: '1px solid rgba(148, 163, 184, 0.24)',
        }}
      >
        {activePhotoUrl ? (
          <>
            <img
              src={activePhotoUrl}
              alt={headline}
              style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
            />
            {showLowerThird && (
              <div
                style={{
                  position: 'absolute',
                  inset: 'auto 0 0 0',
                  padding: '34px 18px 14px',
                  background:
                    'linear-gradient(180deg, rgba(5,9,18,0) 0%, rgba(5,9,18,0.82) 55%, rgba(5,9,18,0.95) 100%)',
                  color: '#f8fafc',
                  fontWeight: 700,
                  fontSize: 15,
                  lineHeight: 1.35,
                }}
              >
                {headline}
              </div>
            )}
          </>
        ) : (
          <div
            style={{
              height: '100%',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 8,
              padding: 16,
              textAlign: 'center',
              color: 'var(--text-secondary)',
            }}
          >
            <ImagePlus size={28} color="#38BDF8" />
            <div style={{ fontSize: 13.5, fontWeight: 600 }}>
              Chưa có ảnh — bấm từ khóa Google Images bên dưới rồi bấm <kbd>Ctrl+V</kbd> để dán
            </div>
          </div>
        )}
      </div>

      {/* Quick Photo Controls */}
      <div className="row-between">
        <div className="row">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!activePhotoUrl || busyCopy}
            onClick={() => void handleCopyImageClipboard()}
          >
            <ClipboardCopy size={15} />
            {busyCopy ? 'Đang xử lý...' : 'Copy Ảnh sang X'}
          </button>

          <button
            type="button"
            className="btn btn-sm"
            disabled={uploading}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={15} />
            {uploading ? 'Đang tải lên...' : 'Tải ảnh lên / Ctrl+V'}
          </button>

          {activePhotoUrl && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={busyCopy}
              onClick={() => void handleDownloadPhoto()}
            >
              <Download size={15} /> Tải PNG
            </button>
          )}
        </div>

        <button
          type="button"
          className={`btn btn-sm ${showLowerThird ? 'btn-warning' : 'btn-ghost'}`}
          onClick={() => setShowLowerThird((v) => !v)}
          title="Bật/tắt dải tiêu đề mỏng kiểu Bloomberg dưới đáy ảnh"
        >
          <Sparkles size={14} />
          {showLowerThird ? 'Chyron đáy: BẬT' : 'Ảnh trần 100%'}
        </button>
      </div>

      <input
        ref={fileInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        style={{ display: 'none' }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void uploadPastedOrSelectedBlob(f);
          e.target.value = '';
        }}
      />

      {/* 1-Click Google Images Search Chips */}
      <div className="card-elevated stack" style={{ gap: 8 }}>
        <div className="row-between">
          <strong style={{ fontSize: 12.5, color: '#7dd3fc' }}>
            🔍 Đề xuất tìm ảnh thật trên Google Images (Mở tab → Copy Image → quay lại bấm Ctrl+V)
          </strong>
        </div>
        <div className="row">
          {effectiveQueries.map((q, idx) => (
            <a
              key={idx}
              href={buildGoogleImagesUrl(q)}
              target="_blank"
              rel="noopener noreferrer"
              className="btn btn-sm"
              style={{ fontSize: 12.5 }}
            >
              <Search size={13} /> {q} <ExternalLink size={12} />
            </a>
          ))}
        </div>
      </div>

      {/* Auto-Suggested Real Photos Gallery (Source + Wikimedia Commons) */}
      {suggestedImages.length > 0 && (
        <div className="stack" style={{ gap: 8 }}>
          <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--text-secondary)' }}>
            Ảnh chụp thực tế gợi ý sẵn ({suggestedImages.length} ảnh — bấm để chọn):
          </span>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(132px, 1fr))',
              gap: 8,
            }}
          >
            {suggestedImages.map((img, idx) => {
              const safeUrl = sanitizeExternalUrl(img.url);
              if (!safeUrl) return null;
              const isSelected = activePhotoUrl === safeUrl && !localObjectUrl;
              return (
                <button
                  key={idx}
                  type="button"
                  onClick={() => {
                    setLocalObjectUrl(null);
                    void onSelectExternalPhoto(safeUrl);
                  }}
                  style={{
                    position: 'relative',
                    padding: 0,
                    border: isSelected ? '2px solid #38bdf8' : '1px solid var(--border-subtle)',
                    borderRadius: 8,
                    overflow: 'hidden',
                    background: '#0b1220',
                    cursor: 'pointer',
                    aspectRatio: '16 / 10',
                  }}
                  title={`${img.title ?? ''} (${img.source ?? 'Photo'} · ${img.license ?? ''})`}
                >
                  <img
                    src={sanitizeExternalUrl(img.thumb_url) ?? safeUrl}
                    alt={img.title || `Gợi ý ${idx + 1}`}
                    loading="lazy"
                    style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
                  />
                  {isSelected && (
                    <span
                      style={{
                        position: 'absolute',
                        top: 5,
                        right: 5,
                        background: '#38bdf8',
                        color: '#06121e',
                        borderRadius: 999,
                        width: 20,
                        height: 20,
                        display: 'grid',
                        placeItems: 'center',
                      }}
                    >
                      <Check size={13} />
                    </span>
                  )}
                  <span
                    style={{
                      position: 'absolute',
                      inset: 'auto 0 0 0',
                      background: 'rgba(6, 11, 22, 0.82)',
                      color: '#cbd5e1',
                      fontSize: 10,
                      padding: '2px 5px',
                      whiteSpace: 'nowrap',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    {img.source || 'Wikimedia'}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
