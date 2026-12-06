import { createClient, type SupabaseClient } from '@supabase/supabase-js';

export interface EnvConfigStatus {
  configured: boolean;
  supabaseUrl: string;
  supabaseAnonKey: string;
  missingFields: string[];
  reason?: string;
}

const PLACEHOLDER_TOKENS = [
  'your-project-ref',
  'your-supabase',
  'placeholder',
  'example',
  'changeme',
];

function isPlaceholder(value: string): boolean {
  const lower = value.toLowerCase();
  return PLACEHOLDER_TOKENS.some((token) => lower.includes(token));
}

function isValidHttpUrl(value: string): boolean {
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:';
  } catch {
    return false;
  }
}

export function getEnvConfigStatus(): EnvConfigStatus {
  const url = String(import.meta.env.VITE_SUPABASE_URL ?? '').trim();
  const anonKey = String(import.meta.env.VITE_SUPABASE_ANON_KEY ?? '').trim();
  const missingFields: string[] = [];

  if (!url) missingFields.push('VITE_SUPABASE_URL');
  if (!anonKey) missingFields.push('VITE_SUPABASE_ANON_KEY');

  if (missingFields.length > 0) {
    return {
      configured: false,
      supabaseUrl: url,
      supabaseAnonKey: anonKey,
      missingFields,
      reason: 'Thiếu biến môi trường công khai của Supabase.',
    };
  }

  if (!isValidHttpUrl(url) || isPlaceholder(url)) {
    return {
      configured: false,
      supabaseUrl: url,
      supabaseAnonKey: anonKey,
      missingFields: ['VITE_SUPABASE_URL'],
      reason: 'VITE_SUPABASE_URL chưa hợp lệ hoặc vẫn đang là giá trị mẫu.',
    };
  }

  if (isPlaceholder(anonKey) || anonKey.length < 20) {
    return {
      configured: false,
      supabaseUrl: url,
      supabaseAnonKey: anonKey,
      missingFields: ['VITE_SUPABASE_ANON_KEY'],
      reason: 'VITE_SUPABASE_ANON_KEY chưa hợp lệ hoặc vẫn đang là giá trị mẫu.',
    };
  }

  return {
    configured: true,
    supabaseUrl: url,
    supabaseAnonKey: anonKey,
    missingFields: [],
  };
}

let cachedClient: SupabaseClient | null = null;

export function getSupabaseClient(): SupabaseClient | null {
  if (cachedClient) return cachedClient;
  const env = getEnvConfigStatus();
  if (!env.configured) return null;

  cachedClient = createClient(env.supabaseUrl, env.supabaseAnonKey, {
    auth: {
      persistSession: true,
      autoRefreshToken: true,
      detectSessionInUrl: false,
    },
  });
  return cachedClient;
}
