import { useCallback, useEffect, useState } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import { Download, Image as ImageIcon, RefreshCw } from 'lucide-react';
import { getNewsCardSignedUrl } from '../lib/signedUrlCache';
import { copyTextToClipboard } from '../utils/clipboard';
import { useToast } from './ToastProvider';

interface NewsCardImageProps {
  client: SupabaseClient;
  storagePath: string | null;
  externalImageUrl?: string | null;
  altText: string;
  draftId: string;
  compact?: boolean;
  showControls?: boolean;
}

export function NewsCardImage({
  client,
  storagePath,
  externalImageUrl = null,
  altText,
  draftId,
  compact = false,
  showControls = false,
}: NewsCardImageProps) {
  const { showToast } = useToast();
  const [signedUrl, setSignedUrl] = useState<string | null>(null);
  const [expiresAtMs, setExpiresAtMs] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [downloading, setDownloading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [extFailed, setExtFailed] = useState<boolean>(false);

  const isCustomUpload = Boolean(storagePath && storagePath.includes('custom-'));
  const preferExternal = Boolean(externalImageUrl && !extFailed && !isCustomUpload);

  useEffect(() => {
    setExtFailed(false);
  }, [externalImageUrl]);

  const loadSignedUrl = useCallback(
    async (forceRefresh = false) => {
      if (!storagePath) {
        setSignedUrl(null);
        setError(null);
        return;
      }
      setLoading(true);
      setError(null);
      const res = await getNewsCardSignedUrl(client, storagePath, forceRefresh);
      if (res.error) {
        setError(res.error);
        setSignedUrl(null);
      } else {
        setSignedUrl(res.url);
        setExpiresAtMs(res.expiresAtMs);
      }
      setLoading(false);
    },
    [client, storagePath],
  );

  useEffect(() => {
    void loadSignedUrl(false);
  }, [loadSignedUrl]);

  const handleDownloadPng = async () => {
    if (!storagePath) return;
    setDownloading(true);
    try {
      let targetUrl = signedUrl;
      if (!targetUrl || Date.now() >= expiresAtMs) {
        const refreshed = await getNewsCardSignedUrl(client, storagePath, true);
        if (refreshed.error || !refreshed.url) {
          throw new Error(refreshed.error ?? 'Không lấy được link tải ảnh PNG.');
        }
        targetUrl = refreshed.url;
        setSignedUrl(targetUrl);
        setExpiresAtMs(refreshed.expiresAtMs);
      }

      const response = await fetch(targetUrl);
      if (!response.ok) {
        throw new Error(`HTTP ${response.status} khi tải ảnh PNG.`);
      }
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = `economic-wire-${draftId.slice(0, 8)}.png`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(objectUrl);
      showToast('Đã tải ảnh PNG về máy.', 'success');
    } catch (err) {
      showToast(
        err instanceof Error ? err.message : 'Lỗi tải PNG. Hãy thử làm mới signed URL.',
        'error',
      );
    } finally {
      setDownloading(false);
    }
  };

  const handleCopyAlt = async () => {
    if (!altText) {
      showToast('Bản tin chưa có Alt Text.', 'info');
      return;
    }
    const ok = await copyTextToClipboard(altText);
    showToast(ok ? 'Đã sao chép Alt Text.' : 'Không thể sao chép Alt Text.', ok ? 'success' : 'error');
  };

  if (preferExternal && externalImageUrl) {
    return (
      <div className="stack">
        <div
          style={{
            position: 'relative',
            aspectRatio: '16 / 9',
            borderRadius: 'var(--radius-sm)',
            overflow: 'hidden',
            background: '#0b1220',
            border: '1px solid var(--border-subtle)',
          }}
        >
          <img
            src={externalImageUrl}
            alt={altText || 'Editorial photo'}
            loading="lazy"
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
            onError={() => setExtFailed(true)}
          />
        </div>
      </div>
    );
  }

  if (!storagePath) {
    return (
      <div
        className="card-elevated"
        style={{
          aspectRatio: '16 / 9',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 6,
          color: 'var(--text-muted)',
        }}
      >
        <ImageIcon size={compact ? 20 : 28} />
        <span style={{ fontSize: 12 }}>Chọn ảnh thật từ gợi ý hoặc dán từ Google Images</span>
      </div>
    );
  }

  return (
    <div className="stack">
      <div
        style={{
          position: 'relative',
          aspectRatio: '16 / 9',
          borderRadius: 'var(--radius-sm)',
          overflow: 'hidden',
          background: '#0b1220',
          border: '1px solid var(--border-subtle)',
        }}
      >
        {loading && <div className="skeleton" style={{ width: '100%', height: '100%' }} />}

        {!loading && error && (
          <div
            style={{
              height: '100%',
              display: 'flex',
              flexDirection: 'column',
              alignItems: 'center',
              justifyContent: 'center',
              padding: 12,
              gap: 8,
              textAlign: 'center',
            }}
          >
            <span style={{ fontSize: 12, color: '#fda4af' }}>
              Signed URL hết hạn hoặc lỗi tải ảnh ({error})
            </span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void loadSignedUrl(true)}
            >
              <RefreshCw size={14} /> Làm mới ảnh
            </button>
          </div>
        )}

        {!loading && !error && signedUrl && (
          <img
            src={signedUrl}
            alt={altText || 'Economic Wire AI News Card'}
            style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }}
            onError={() => {
              setError('Link ảnh tạm thời đã hết hạn.');
            }}
          />
        )}
      </div>

      {showControls && (
        <div className="row">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => void handleDownloadPng()}
            disabled={downloading}
          >
            <Download size={16} />
            {downloading ? 'Đang tải...' : 'Tải ảnh PNG'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void loadSignedUrl(true)}
            disabled={loading}
          >
            <RefreshCw size={16} />
            Làm mới Signed URL
          </button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => void handleCopyAlt()}>
            Copy Alt Text
          </button>
        </div>
      )}
    </div>
  );
}
