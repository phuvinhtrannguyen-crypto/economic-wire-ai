import type { SupabaseClient } from '@supabase/supabase-js';

interface CacheEntry {
  url: string;
  expiresAtMs: number;
}

const SIGNED_URL_TTL_SECONDS = 120;
const CLIENT_CACHE_TTL_MS = 95_000;
const cache = new Map<string, CacheEntry>();

export interface SignedUrlResult {
  url: string | null;
  expiresAtMs: number;
  error?: string;
}

export function clearSignedUrlCache(path?: string): void {
  if (path) {
    cache.delete(path);
  } else {
    cache.clear();
  }
}

export async function getNewsCardSignedUrl(
  client: SupabaseClient,
  storagePath: string | null | undefined,
  forceRefresh = false,
): Promise<SignedUrlResult> {
  if (!storagePath) {
    return { url: null, expiresAtMs: 0 };
  }

  const now = Date.now();
  if (!forceRefresh) {
    const existing = cache.get(storagePath);
    if (existing && existing.expiresAtMs > now) {
      return { url: existing.url, expiresAtMs: existing.expiresAtMs };
    }
  }

  const { data, error } = await client.storage
    .from('news-cards')
    .createSignedUrl(storagePath, SIGNED_URL_TTL_SECONDS);

  if (error || !data?.signedUrl) {
    return {
      url: null,
      expiresAtMs: 0,
      error: error?.message ?? 'Không tạo được signed URL cho ảnh thẻ tin.',
    };
  }

  const expiresAtMs = now + CLIENT_CACHE_TTL_MS;
  cache.set(storagePath, { url: data.signedUrl, expiresAtMs });
  return { url: data.signedUrl, expiresAtMs };
}
