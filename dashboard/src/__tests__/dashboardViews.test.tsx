import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { SupabaseClient } from '@supabase/supabase-js';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../App';
import type { DraftRow, NotificationRow, RunRow, SourceRow } from '../types/database';

function makeMockDraft(overrides: Partial<DraftRow> = {}): DraftRow {
  return {
    id: '11111111-1111-4111-8111-111111111111',
    event_id: '22222222-2222-4222-8222-222222222222',
    idempotency_key: 'evt-1-rev-1',
    revision: 1,
    version_lock: 3,
    status: 'ready',
    verification_status: 'verified',
    topic: 'inflation',
    region: 'US',
    article_language: 'en',
    headline_en: 'US CPI increases 0.3% in November',
    headline_vi: 'Lạm phát CPI Mỹ tháng 11 tăng 0.3% <script>alert(1)</script>',
    summary_vi: 'Consumer prices matched consensus expectations in November.',
    article_en:
      'U.S. consumer prices rose **0.3% month-over-month** in November according to official Bureau of Labor Statistics data.\n\n## Key Developments & Data Breakdown\n- Headline CPI advanced 0.3% MoM while core shelter inflation moderated.\n- Dangerous payload <script>window.__xss=1</script> is rendered safely as text.\n\n## Market & Cross-Asset Implications\nTreasury yields held steady following the release.',
    potential_impact_vi: 'Fed rate path expectations remain anchored near current projections.',
    post_en: 'US CPI rose 0.3% MoM in Nov. https://www.bls.gov/cpi/',
    post_vi: 'CPI Mỹ tháng 11 tăng 0.3% so với tháng trước.',
    thread_en: ['1/ US CPI rose 0.3% MoM.', '2/ Core CPI rose 0.2%.'],
    thread_vi: ['1/ CPI Mỹ tăng 0.3%.', '2/ CPI lõi tăng 0.2%.'],
    card_headline: 'US CPI +0.3% MoM',
    card_metric: '0.3%',
    card_template: 'MACRO_DATA',
    card_storage_path: '11111111-1111-4111-8111-111111111111/rev-1.png',
    card_alt_text: 'US CPI November card',
    source_image_url: 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1a/Eccles_Building.jpg/1280px-Eccles_Building.jpg',
    suggested_images: [
      {
        url: 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1a/Eccles_Building.jpg/1280px-Eccles_Building.jpg',
        thumb_url: 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1a/Eccles_Building.jpg/1280px-Eccles_Building.jpg',
        title: 'Federal Reserve Eccles Building',
        source: 'Wikimedia Commons',
        license: 'CC BY-SA',
      },
    ],
    image_search_queries: [
      'Jerome Powell Federal Reserve press conference',
      'US Bureau of Labor Statistics inflation report',
    ],
    reply_source_text:
      'Source: U.S. Bureau of Labor Statistics — https://www.bls.gov/news.release/cpi.nr0.htm',
    primary_source_url: 'https://www.bls.gov/news.release/cpi.nr0.htm',
    primary_source_name: 'U.S. Bureau of Labor Statistics',
    claims: [
      { text: 'Headline CPI rose 0.3% MoM.', evidence_ids: ['ev-1'], kind: 'fact' },
    ],
    key_figures: [
      {
        label: 'CPI MoM',
        value: '0.3',
        unit: '%',
        period: '2026-11',
        figure_kind: 'actual',
        evidence_ids: ['ev-1'],
      },
    ],
    evidence_items: [
      {
        evidence_id: 'ev-1',
        source_id: 'bls_news',
        source_name: 'BLS',
        source_type: 'rss',
        trust_tier: 'official_primary',
        independent_group_key: 'bls.gov',
        url: 'https://www.bls.gov/news.release/cpi.nr0.htm',
        title: 'Consumer Price Index Summary',
        excerpt: 'CPI increased 0.3 percent in November <img src=x onerror=alert(1)>',
        published_at: '2026-12-06T13:30:00Z',
        is_official_primary: true,
      },
    ],
    risk_flags: [],
    score_breakdown: {
      economic_impact: 26,
      reliability_evidence: 28,
      timeliness: 18,
      audience_relevance: 9,
      novelty: 8,
      total_score: 89,
      tier: 'standard',
    },
    total_score: 89,
    is_breaking: false,
    what_changed: null,
    published_x_url: null,
    event_at: '2026-12-06T13:30:00Z',
    approved_by: null,
    approved_at: null,
    published_manual_at: null,
    created_at: '2026-12-06T14:00:00Z',
    updated_at: '2026-12-06T14:00:00Z',
    ...overrides,
  };
}

interface MockClientOptions {
  authenticated?: boolean;
  isAdmin?: boolean;
  adminRole?: 'admin' | 'super_admin';
  draft?: DraftRow;
  rpcConflict?: boolean;
}

function createMockSupabase(options: MockClientOptions = {}) {
  const {
    authenticated = true,
    isAdmin = true,
    adminRole = 'admin',
    draft = makeMockDraft(),
    rpcConflict = false,
  } = options;

  let currentDraft = { ...draft };
  const auditInserts: Array<Record<string, unknown>> = [];
  const rpcCalls: Array<{ fn: string; args: Record<string, unknown> }> = [];
  const functionCalls: Array<{ name: string; body: Record<string, unknown> }> = [];
  const updateUserCalls: Array<Record<string, unknown>> = [];
  const sourceUpdates: Array<Record<string, unknown>> = [];

  const sampleRun: RunRow = {
    id: 'run-1',
    job_name: 'hourly',
    dry_run: false,
    status: 'succeeded',
    started_at: '2026-12-06T14:07:00Z',
    finished_at: '2026-12-06T14:08:10Z',
    sources_checked: 12,
    sources_failed: 1,
    articles_fetched: 48,
    articles_new: 9,
    events_clustered: 4,
    ai_calls_used: 3,
    ai_cache_hits: 1,
    drafts_created: 2,
    drafts_updated: 1,
    notifications_queued: 1,
    notifications_sent: 1,
    source_errors: { oecd_rss: 'HTTP 503 Service Unavailable' },
    notes: 'Completed cleanly',
    created_at: '2026-12-06T14:07:00Z',
    updated_at: '2026-12-06T14:08:10Z',
  };

  const sampleSource: SourceRow = {
    id: 'bls_news',
    name: 'U.S. Bureau of Labor Statistics (BLS)',
    source_type: 'rss',
    url: 'https://www.bls.gov/feed/bls_latest.rss',
    language: 'en',
    region: 'US',
    topics: ['inflation', 'jobs'],
    trust_tier: 'official_primary',
    enabled: true,
    audit_status: 'passed',
    max_items_per_run: 25,
    rate_limit: {},
    content_access: 'permitted_excerpt',
    attribution: 'BLS',
    notes: '',
    etag: null,
    last_modified: null,
    last_fetched_at: '2026-12-06T14:07:00Z',
    last_success_at: '2026-12-06T14:07:00Z',
    last_error: null,
    consecutive_failures: 0,
    created_at: '2026-12-06T01:00:00Z',
    updated_at: '2026-12-06T14:07:00Z',
  };

  const sampleNotif: NotificationRow = {
    id: 'notif-1',
    draft_id: currentDraft.id,
    recap_id: null,
    kind: 'draft_alert',
    dedup_key: 'dedup-1',
    chat_id: '123456',
    message_text: 'US CPI alert pending manual check',
    photo_storage_path: currentDraft.card_storage_path,
    dashboard_url: null,
    source_url: currentDraft.primary_source_url,
    status: 'delivery_unknown',
    lease_token: null,
    lease_expires_at: null,
    attempts: 1,
    next_retry_at: null,
    telegram_message_ids: [],
    last_error: 'Timeout waiting for Telegram response',
    sent_at: null,
    created_at: '2026-12-06T14:08:00Z',
    updated_at: '2026-12-06T14:08:00Z',
  };

  const createQueryBuilder = (table: string) => {
    let op: 'select' | 'insert' | 'update' | 'upsert' = 'select';
    let payload: Record<string, unknown> | null = null;
    const filters: Record<string, unknown> = {};

    const resolveResult = () => {
      if (table === 'admin_users') {
        if (!isAdmin) return { data: null, error: null };
        return {
          data: {
            id: 'adm-1',
            user_id: 'user-admin-1',
            email: 'admin@economicwire.local',
            role: adminRole,
            is_active: true,
            created_by: null,
            created_at: '2026-12-01T00:00:00Z',
            updated_at: '2026-12-01T00:00:00Z',
          },
          error: null,
        };
      }

      if (table === 'audit_logs' && op === 'insert') {
        if (payload) auditInserts.push(payload);
        return { data: null, error: null };
      }

      if (table === 'drafts') {
        if (filters.id) {
          return { data: currentDraft, error: null };
        }
        return { data: [currentDraft], count: 1, error: null };
      }

      if (table === 'events') {
        return {
          data: filters.id
            ? {
                id: currentDraft.event_id,
                cluster_key: 'us-cpi-nov',
                canonical_title: 'US CPI November',
                topic: 'inflation',
                region: 'US',
                entities: ['BLS'],
                reporting_period: '2026-11',
                event_at: '2026-12-06T13:30:00Z',
                first_seen_at: '2026-12-06T13:35:00Z',
                last_updated_at: '2026-12-06T14:00:00Z',
                independent_group_keys: ['bls.gov'],
                has_official_primary: true,
                verification_status: 'verified',
                latest_revision: 1,
                what_changed: null,
                created_at: '2026-12-06T13:35:00Z',
                updated_at: '2026-12-06T14:00:00Z',
              }
            : [
                {
                  id: currentDraft.event_id,
                  first_seen_at: new Date().toISOString(),
                  verification_status: 'verified',
                },
              ],
          error: null,
        };
      }

      if (table === 'runs') {
        return { data: [sampleRun], error: null };
      }

      if (table === 'sources') {
        if (op === 'update' && payload) {
          sourceUpdates.push(payload);
          return { data: { ...sampleSource, ...payload }, error: null };
        }
        return { data: [sampleSource], error: null };
      }

      if (table === 'notifications') {
        if (op === 'update' && payload) {
          return { data: { ...sampleNotif, ...payload }, error: null };
        }
        return { data: [sampleNotif], error: null };
      }

      if (table === 'ai_cache') {
        return {
          data: [
            {
              id: 'cache-1',
              token_usage: { total_tokens: 1250 },
              created_at: '2026-12-06T14:05:00Z',
            },
          ],
          error: null,
        };
      }

      if (table === 'app_settings') {
        if (op === 'upsert') {
          return { data: null, error: null };
        }
        return {
          data: [
            { key: 'brand_name', value: 'Economic Wire AI' },
            { key: 'default_post_language', value: 'en' },
            { key: 'telegram_enabled', value: false },
          ],
          error: null,
        };
      }

      return { data: [], error: null };
    };

    const builder: Record<string, unknown> = {
      select: () => builder,
      insert: (row: Record<string, unknown>) => {
        op = 'insert';
        payload = row;
        return builder;
      },
      update: (row: Record<string, unknown>) => {
        op = 'update';
        payload = row;
        return builder;
      },
      upsert: (row: Record<string, unknown>) => {
        op = 'upsert';
        payload = row;
        return builder;
      },
      eq: (col: string, val: unknown) => {
        filters[col] = val;
        return builder;
      },
      in: () => builder,
      gte: () => builder,
      ilike: () => builder,
      or: () => builder,
      order: () => builder,
      limit: () => builder,
      range: () => builder,
      maybeSingle: () => Promise.resolve(resolveResult()),
      single: () => Promise.resolve(resolveResult()),
      then: (resolve: (val: unknown) => void, reject?: (err: unknown) => void) =>
        Promise.resolve(resolveResult()).then(resolve, reject),
    };

    return builder;
  };

  const client = {
    auth: {
      getSession: vi.fn().mockResolvedValue({
        data: {
          session: authenticated
            ? {
                user: {
                  id: 'user-admin-1',
                  email: 'admin@economicwire.local',
                },
              }
            : null,
        },
        error: null,
      }),
      onAuthStateChange: vi.fn().mockReturnValue({
        data: { subscription: { unsubscribe: vi.fn() } },
      }),
      signInWithPassword: vi.fn().mockResolvedValue({ data: {}, error: null }),
      resetPasswordForEmail: vi.fn().mockResolvedValue({ data: {}, error: null }),
      updateUser: vi.fn(async (attrs: Record<string, unknown>) => {
        updateUserCalls.push(attrs);
        return { data: { user: { id: 'user-admin-1' } }, error: null };
      }),
      signOut: vi.fn().mockResolvedValue({ error: null }),
    },
    from: vi.fn((table: string) => createQueryBuilder(table)),
    functions: {
      invoke: vi.fn(async (name: string, opts?: { body?: Record<string, unknown> }) => {
        functionCalls.push({ name, body: opts?.body ?? {} });
        return { data: { user_id: 'user-new-99', ...(opts?.body ?? {}) }, error: null };
      }),
    },
    rpc: vi.fn(async (fn: string, args: Record<string, unknown> = {}) => {
      rpcCalls.push({ fn, args });
      if (fn === 'list_managed_accounts') {
        return {
          data: [
            {
              user_id: 'user-admin-1',
              email: 'admin@economicwire.local',
              auth_created_at: '2026-12-01T00:00:00Z',
              last_sign_in_at: '2026-12-06T14:00:00Z',
              admin_role: adminRole,
              is_active: true,
            },
            {
              user_id: 'user-other-2',
              email: 'editor@economicwire.local',
              auth_created_at: '2026-12-02T00:00:00Z',
              last_sign_in_at: null,
              admin_role: 'admin',
              is_active: true,
            },
          ],
          error: null,
        };
      }
      if (fn === 'grant_admin_by_email' || fn === 'set_admin_status') {
        return { data: { ok: true }, error: null };
      }
      if (rpcConflict) {
        return {
          data: null,
          error: { code: '40001', message: 'version_lock conflict: stale version' },
        };
      }
      const patch = (args.p_patch ?? {}) as Record<string, unknown>;
      currentDraft = {
        ...currentDraft,
        ...patch,
        version_lock: currentDraft.version_lock + 1,
      };
      return { data: currentDraft, error: null };
    }),
    storage: {
      from: vi.fn(() => ({
        createSignedUrl: vi.fn().mockResolvedValue({
          data: { signedUrl: 'https://supabase.local/storage/v1/object/sign/news-cards/rev-1.png?token=abc' },
          error: null,
        }),
      })),
    },
  } as unknown as SupabaseClient;

  return { client, auditInserts, rpcCalls, functionCalls, updateUserCalls, sourceUpdates };
}

describe('Dashboard Views & Guards', () => {
  beforeEach(() => {
    window.location.hash = '#/';
  });

  it('shows configuration guide when Supabase client is null (missing env)', () => {
    render(<App injectedClient={null} />);
    expect(screen.getByText(/Chưa cấu hình kết nối Supabase/i)).toBeInTheDocument();
    expect(screen.getAllByText(/VITE_SUPABASE_URL/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/VITE_SUPABASE_ANON_KEY/).length).toBeGreaterThan(0);
  });

  it('shows login screen without public signup when unauthenticated', async () => {
    const { client } = createMockSupabase({ authenticated: false });
    render(<App injectedClient={client} />);

    expect(await screen.findByText(/Đăng nhập quản trị viên/i)).toBeInTheDocument();
    expect(screen.queryByText(/Đăng ký/i)).not.toBeInTheDocument();
  });

  it('blocks authenticated non-admin users when admin_users check returns empty', async () => {
    const { client } = createMockSupabase({ authenticated: true, isAdmin: false });
    render(<App injectedClient={client} />);

    expect(await screen.findByText(/Tài khoản chưa được cấp quyền admin/i)).toBeInTheDocument();
  });

  it('renders Overview KPIs, SVG chart, and navigates across Inbox, Sources, Settings, and Logs', async () => {
    const user = userEvent.setup();
    const { client, sourceUpdates } = createMockSupabase();
    render(<App injectedClient={client} />);

    expect(await screen.findByText(/Tổng quan hệ thống/i)).toBeInTheDocument();
    expect(await screen.findByText(/1[.,]250/)).toBeInTheDocument(); // AI tokens
    expect(
      screen.getByRole('img', { name: /Biểu đồ hoạt động bản tin theo ngày giờ Việt Nam/i }),
    ).toBeInTheDocument();

    // Navigate to Inbox
    await user.click(screen.getAllByRole('link', { name: /Hộp tin/i })[0]!);
    expect(await screen.findByText(/Hộp tin kinh tế/i)).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Việt Nam · Tiếng Việt/i })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /Nhật Bản · 日本語/i })).toBeInTheDocument();
    expect(await screen.findByText(/1 nhóm nguồn độc lập/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Copy EN/i })).toBeInTheDocument();

    // Navigate to Sources
    await user.click(screen.getAllByRole('link', { name: /Nguồn tin/i })[0]!);
    expect(await screen.findByText(/Chính sách an toàn nguồn tin/i)).toBeInTheDocument();
    const switchBtn = screen.getByRole('switch', {
      name: /Bật hoặc tắt nguồn U\.S\. Bureau of Labor Statistics/i,
    });
    await user.click(switchBtn);
    await waitFor(() => {
      expect(sourceUpdates).toHaveLength(1);
      expect(sourceUpdates[0]).toEqual({ enabled: false });
    });

    // Navigate to Settings
    await user.click(screen.getAllByRole('link', { name: /Cài đặt/i })[0]!);
    expect(await screen.findByText(/Thay đổi có hiệu lực từ lượt chạy kế tiếp/i)).toBeInTheDocument();
    expect(screen.getByText(/7 \* \* \* \*/)).toBeInTheDocument();

    // Navigate to Logs
    await user.click(screen.getAllByRole('link', { name: /Nhật ký/i })[0]!);
    expect(await screen.findByText(/Thông báo Telegram cần xử lý/i)).toBeInTheDocument();
    expect(screen.getByText(/Không rõ trạng thái gửi/i)).toBeInTheDocument();
  });

  it('renders DraftDetail with XSS escaping, X weighted counter, optimistic lock edit, and manual publish confirmation', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const user = userEvent.setup();
    const { client, rpcCalls, auditInserts } = createMockSupabase();
    window.location.hash = '#/drafts/11111111-1111-4111-8111-111111111111';

    render(<App injectedClient={client} />);

    // Headline with <script> tag renders safely as escaped text, not executed script
    expect(
      await screen.findByRole('heading', {
        name: /Lạm phát CPI Mỹ tháng 11 tăng 0\.3%/i,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: /Key Developments & Data Breakdown/i }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Copy X Long-Post/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Copy Ảnh sang X/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Copy Reply Nguồn/i })).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /Jerome Powell Federal Reserve press conference/i }),
    ).toBeInTheDocument();
    expect(document.querySelector('script')).toBeNull();
    expect(document.querySelector('img[src="x"]')).toBeNull();

    // Verify no verification_status elevation button exists
    expect(screen.queryByRole('button', { name: /nâng.*verified/i })).not.toBeInTheDocument();

    // Edit post_en and save via update_draft_with_lock
    const postEnField = screen.getByLabelText(/Bài đăng X Tiếng Anh \(post_en\)/i);
    await user.clear(postEnField);
    await user.type(postEnField, 'Updated CPI headline https://www.bls.gov/cpi/');
    await user.click(screen.getByRole('button', { name: /Lưu chỉnh sửa/i }));

    await waitFor(() => {
      expect(rpcCalls.length).toBeGreaterThanOrEqual(1);
      expect(rpcCalls[0]?.fn).toBe('update_draft_with_lock');
      expect(rpcCalls[0]?.args.p_expected_version).toBe(3);
    });

    // Manual X publish requires explicit modal confirmation & never calls X API
    await user.click(screen.getByRole('button', { name: /Đánh dấu đã đăng X thủ công/i }));
    const urlInput = await screen.findByLabelText(/URL bài đăng X/i);
    await user.type(urlInput, 'https://x.com/economicwire/status/999999');
    await user.click(screen.getByRole('button', { name: /Xác nhận đã đăng X thủ công/i }));

    await waitFor(() => {
      const lastCall = rpcCalls[rpcCalls.length - 1];
      expect(lastCall?.fn).toBe('update_draft_with_lock');
      expect((lastCall?.args.p_patch as Record<string, unknown>).status).toBe(
        'published_manual',
      );
      expect(auditInserts.some((a) => a.action === 'draft_published_manual')).toBe(true);
    });

    // Ensure zero fetch calls went to twitter / x.com
    for (const call of fetchSpy.mock.calls) {
      const reqUrl = String(call[0] ?? '');
      expect(reqUrl).not.toContain('api.twitter.com');
      expect(reqUrl).not.toContain('x.com');
    }
    fetchSpy.mockRestore();
  });

  it('surfaces optimistic concurrency conflict banner on 40001 version_lock failure', async () => {
    const user = userEvent.setup();
    const { client } = createMockSupabase({ rpcConflict: true });
    window.location.hash = '#/drafts/11111111-1111-4111-8111-111111111111';

    render(<App injectedClient={client} />);
    await screen.findByRole('button', { name: /Lưu chỉnh sửa/i });
    await user.click(screen.getByRole('button', { name: /Lưu chỉnh sửa/i }));

    expect(
      await screen.findByText(/Xung đột phiên bản \(version_lock=3 đã cũ\)/i),
    ).toBeInTheDocument();
  });

  it('allows regular admin to change password while hiding super_admin user management', async () => {
    const user = userEvent.setup();
    const { client, updateUserCalls } = createMockSupabase({ adminRole: 'admin' });
    window.location.hash = '#/settings';

    render(<App injectedClient={client} />);

    expect(await screen.findByRole('heading', { name: /Đổi mật khẩu tài khoản/i })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Tạo tài khoản mới/i })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: /Cấp quyền Admin cho tài khoản khác/i }),
    ).not.toBeInTheDocument();

    await user.type(screen.getByLabelText(/^Mật khẩu mới$/i), 'NewStrongPass#2026');
    await user.type(screen.getByLabelText(/Xác nhận mật khẩu mới/i), 'NewStrongPass#2026');
    await user.click(screen.getByRole('button', { name: /^Đổi mật khẩu$/i }));

    await waitFor(() => {
      expect(updateUserCalls).toEqual([{ password: 'NewStrongPass#2026' }]);
    });
  });

  it('allows super_admin to create accounts, grant admin roles, and manage existing users', async () => {
    const user = userEvent.setup();
    const { client, functionCalls, rpcCalls } = createMockSupabase({ adminRole: 'super_admin' });
    window.location.hash = '#/settings';

    render(<App injectedClient={client} />);

    expect(await screen.findByRole('heading', { name: /Tạo tài khoản mới/i })).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: /Cấp quyền Admin cho tài khoản khác/i }),
    ).toBeInTheDocument();
    expect(await screen.findByText('editor@economicwire.local')).toBeInTheDocument();

    // 1. Create account via Edge Function
    await user.type(screen.getByLabelText(/Email tài khoản mới/i), 'newop@domain.com');
    await user.type(screen.getByLabelText(/Mật khẩu khởi tạo/i), 'InitPass#2026');
    await user.click(screen.getByRole('button', { name: /^Tạo tài khoản mới$/i }));

    await waitFor(() => {
      expect(functionCalls).toEqual([
        {
          name: 'admin-create-user',
          body: { email: 'newop@domain.com', password: 'InitPass#2026', role: 'admin' },
        },
      ]);
    });

    // 2. Grant role via grant_admin_by_email RPC
    await user.type(screen.getByLabelText(/Email cần cấp quyền/i), 'existing@domain.com');
    await user.click(screen.getByRole('button', { name: /^Cấp quyền Admin$/i }));

    await waitFor(() => {
      expect(
        rpcCalls.some(
          (c) =>
            c.fn === 'grant_admin_by_email' &&
            c.args.p_email === 'existing@domain.com' &&
            c.args.p_role === 'admin',
        ),
      ).toBe(true);
    });

    // 3. Toggle status on non-self account
    await user.click(screen.getByRole('button', { name: /Khóa quyền/i }));
    await waitFor(() => {
      expect(
        rpcCalls.some(
          (c) =>
            c.fn === 'set_admin_status' &&
            c.args.p_target_user_id === 'user-other-2' &&
            c.args.p_is_active === false,
        ),
      ).toBe(true);
    });

    // 4. Reset password for managed account
    const resetButtons = screen.getAllByRole('button', { name: /^Đặt lại mật khẩu$/i });
    await user.click(resetButtons[1]!);
    const resetInput = screen.getByLabelText(/Mật khẩu đặt lại cho editor@economicwire\.local/i);
    await user.type(resetInput, 'ResetClean#2026');
    await user.click(screen.getByRole('button', { name: /^Lưu mật khẩu mới$/i }));

    await waitFor(() => {
      expect(functionCalls).toContainEqual({
        name: 'admin-create-user',
        body: {
          action: 'reset_password',
          target_user_id: 'user-other-2',
          password: 'ResetClean#2026',
        },
      });
    });
  });

  it('blocks Vietnamese Unikey diacritics when changing password and supports visibility toggle + forgot password on LoginScreen', async () => {
    const user = userEvent.setup();
    const { client, updateUserCalls } = createMockSupabase({ adminRole: 'admin' });
    window.location.hash = '#/settings';

    const { unmount } = render(<App injectedClient={client} />);
    await screen.findByRole('heading', { name: /Đổi mật khẩu tài khoản/i });

    const newPw = screen.getByLabelText(/^Mật khẩu mới$/i) as HTMLInputElement;
    const confirmPw = screen.getByLabelText(/Xác nhận mật khẩu mới/i) as HTMLInputElement;
    expect(newPw.type).toBe('password');

    await user.click(screen.getByRole('button', { name: /Hiện mật khẩu mới/i }));
    expect(newPw.type).toBe('text');

    await user.type(newPw, 'MậtKhẩu#2026');
    await user.type(confirmPw, 'MậtKhẩu#2026');
    await user.click(screen.getByRole('button', { name: /^Đổi mật khẩu$/i }));

    expect(
      await screen.findByRole('alert'),
    ).toHaveTextContent(/Phát hiện chữ Tiếng Việt có dấu/i);
    expect(updateUserCalls).toHaveLength(0);

    unmount();

    // Verify LoginScreen show/hide toggle + forgot password email recovery
    const unauth = createMockSupabase({ authenticated: false });
    render(<App injectedClient={unauth.client} />);
    const emailInput = await screen.findByLabelText(/Email quản trị/i);
    const loginPwInput = screen.getByLabelText(/^Mật khẩu$/i) as HTMLInputElement;
    expect(loginPwInput.type).toBe('password');

    await user.click(screen.getByRole('button', { name: /Hiện mật khẩu/i }));
    expect(loginPwInput.type).toBe('text');

    await user.type(emailInput, 'phuvinhtrannguyen@gmail.com');
    await user.click(
      screen.getByRole('button', { name: /Quên mật khẩu\? Gửi link đặt lại qua Email/i }),
    );
    expect(await screen.findByText(/Đã gửi link khôi phục mật khẩu tới/i)).toBeInTheDocument();
  });
});
