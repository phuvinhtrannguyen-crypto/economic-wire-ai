import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type { SupabaseClient } from '@supabase/supabase-js';
import { Clock, Info, RefreshCw, Save } from 'lucide-react';
import { useToast } from '../components/ToastProvider';
import { AccountSecurityPanel } from '../components/AccountSecurityPanel';
import { recordAdminAuditLog } from '../lib/audit';
import type { AppSettingKey, AppSettingRow, ScoringThresholdsSetting } from '../types/database';

interface SettingsPageProps {
  client: SupabaseClient;
  userId: string;
  adminEmail?: string | null;
  adminRole?: 'admin' | 'super_admin';
  onBrandNameUpdate: (brandName: string) => void;
  onDataLoaded: () => void;
}

interface SettingsFormState {
  brand_name: string;
  default_post_language: 'en' | 'vi' | 'bilingual';
  telegram_enabled: boolean;
  max_notifications_per_run: number;
  max_notifications_per_day: number;
  max_ai_calls_per_run: number;
  max_ai_calls_per_day: number;
  daily_recap_enabled: boolean;
  daily_recap_hour_local: number;
  scoring_thresholds: ScoringThresholdsSetting;
}

const DEFAULT_SETTINGS: SettingsFormState = {
  brand_name: 'Economic Wire AI',
  default_post_language: 'en',
  telegram_enabled: false,
  max_notifications_per_run: 5,
  max_notifications_per_day: 10,
  max_ai_calls_per_run: 10,
  max_ai_calls_per_day: 100,
  daily_recap_enabled: true,
  daily_recap_hour_local: 20,
  scoring_thresholds: {
    breaking_min: 90,
    telegram_min: 70,
    dashboard_min: 50,
  },
};

const EDITABLE_KEYS: AppSettingKey[] = [
  'brand_name',
  'default_post_language',
  'telegram_enabled',
  'max_notifications_per_run',
  'max_notifications_per_day',
  'max_ai_calls_per_run',
  'max_ai_calls_per_day',
  'daily_recap_enabled',
  'daily_recap_hour_local',
  'scoring_thresholds',
];

function asPositiveInt(val: unknown, fallback: number): number {
  const n = typeof val === 'number' ? val : Number(val);
  return Number.isFinite(n) && n >= 0 ? Math.trunc(n) : fallback;
}

function asBoolean(val: unknown, fallback: boolean): boolean {
  if (typeof val === 'boolean') return val;
  if (val === 'true') return true;
  if (val === 'false') return false;
  return fallback;
}

export function SettingsPage({
  client,
  userId,
  adminEmail = null,
  adminRole = 'admin',
  onBrandNameUpdate,
  onDataLoaded,
}: SettingsPageProps) {
  const { showToast } = useToast();
  const [form, setForm] = useState<SettingsFormState>(DEFAULT_SETTINGS);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const { data, error: queryErr } = await client
        .from('app_settings')
        .select('*')
        .in('key', EDITABLE_KEYS);

      if (queryErr) throw new Error(queryErr.message);

      const map = new Map<AppSettingKey, unknown>();
      for (const row of (data ?? []) as AppSettingRow[]) {
        map.set(row.key, row.value);
      }

      const rawThresholds = map.get('scoring_thresholds') as
        | Partial<ScoringThresholdsSetting>
        | undefined;
      const rawLang = String(map.get('default_post_language') ?? 'en');
      const lang: SettingsFormState['default_post_language'] =
        rawLang === 'vi' || rawLang === 'bilingual' ? rawLang : 'en';

      const nextBrand =
        typeof map.get('brand_name') === 'string' && String(map.get('brand_name')).trim()
          ? String(map.get('brand_name'))
          : DEFAULT_SETTINGS.brand_name;

      setForm({
        brand_name: nextBrand,
        default_post_language: lang,
        telegram_enabled: asBoolean(
          map.get('telegram_enabled'),
          DEFAULT_SETTINGS.telegram_enabled,
        ),
        max_notifications_per_run: asPositiveInt(
          map.get('max_notifications_per_run'),
          DEFAULT_SETTINGS.max_notifications_per_run,
        ),
        max_notifications_per_day: asPositiveInt(
          map.get('max_notifications_per_day'),
          DEFAULT_SETTINGS.max_notifications_per_day,
        ),
        max_ai_calls_per_run: asPositiveInt(
          map.get('max_ai_calls_per_run'),
          DEFAULT_SETTINGS.max_ai_calls_per_run,
        ),
        max_ai_calls_per_day: asPositiveInt(
          map.get('max_ai_calls_per_day'),
          DEFAULT_SETTINGS.max_ai_calls_per_day,
        ),
        daily_recap_enabled: asBoolean(
          map.get('daily_recap_enabled'),
          DEFAULT_SETTINGS.daily_recap_enabled,
        ),
        daily_recap_hour_local: Math.min(
          23,
          asPositiveInt(
            map.get('daily_recap_hour_local'),
            DEFAULT_SETTINGS.daily_recap_hour_local,
          ),
        ),
        scoring_thresholds: {
          breaking_min: asPositiveInt(
            rawThresholds?.breaking_min,
            DEFAULT_SETTINGS.scoring_thresholds.breaking_min,
          ),
          telegram_min: asPositiveInt(
            rawThresholds?.telegram_min,
            DEFAULT_SETTINGS.scoring_thresholds.telegram_min,
          ),
          dashboard_min: asPositiveInt(
            rawThresholds?.dashboard_min,
            DEFAULT_SETTINGS.scoring_thresholds.dashboard_min,
          ),
        },
      });
      onBrandNameUpdate(nextBrand);
      onDataLoaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Không tải được cài đặt hệ thống.');
    } finally {
      setLoading(false);
    }
  }, [client, onBrandNameUpdate, onDataLoaded]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  const handleSave = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!form.brand_name.trim()) {
      showToast('Tên thương hiệu không được để trống.', 'error');
      return;
    }

    const { breaking_min, telegram_min, dashboard_min } = form.scoring_thresholds;
    if (
      dashboard_min < 0 ||
      telegram_min < dashboard_min ||
      breaking_min < telegram_min ||
      breaking_min > 100
    ) {
      showToast(
        'Ngưỡng điểm không hợp lệ: cần 0 <= dashboard_min <= telegram_min <= breaking_min <= 100.',
        'error',
      );
      return;
    }

    setSaving(true);
    try {
      const payload: Array<{
        key: AppSettingKey;
        value: unknown;
        description: string;
        updated_by: string;
      }> = [
        {
          key: 'brand_name',
          value: form.brand_name.trim(),
          description: 'Tên thương hiệu hiển thị trên News Card và Dashboard',
          updated_by: userId,
        },
        {
          key: 'default_post_language',
          value: form.default_post_language,
          description: 'Ngôn ngữ bài X mặc định (en, vi, bilingual)',
          updated_by: userId,
        },
        {
          key: 'telegram_enabled',
          value: form.telegram_enabled,
          description: 'Bật/tắt gửi thông báo Telegram ở lượt chạy kế tiếp',
          updated_by: userId,
        },
        {
          key: 'max_notifications_per_run',
          value: form.max_notifications_per_run,
          description: 'Giới hạn số tin gửi Telegram mỗi lượt',
          updated_by: userId,
        },
        {
          key: 'max_notifications_per_day',
          value: form.max_notifications_per_day,
          description: 'Giới hạn số tin gửi Telegram mỗi ngày',
          updated_by: userId,
        },
        {
          key: 'max_ai_calls_per_run',
          value: form.max_ai_calls_per_run,
          description: 'Giới hạn số lượt gọi Gemini mỗi lượt',
          updated_by: userId,
        },
        {
          key: 'max_ai_calls_per_day',
          value: form.max_ai_calls_per_day,
          description: 'Giới hạn số lượt gọi Gemini mỗi ngày',
          updated_by: userId,
        },
        {
          key: 'daily_recap_enabled',
          value: form.daily_recap_enabled,
          description: 'Bật/tắt tổng hợp cuối ngày (Daily Recap)',
          updated_by: userId,
        },
        {
          key: 'daily_recap_hour_local',
          value: form.daily_recap_hour_local,
          description: 'Giờ gửi Daily Recap theo Asia/Ho_Chi_Minh',
          updated_by: userId,
        },
        {
          key: 'scoring_thresholds',
          value: form.scoring_thresholds,
          description: 'Ngưỡng điểm breaking / telegram / dashboard',
          updated_by: userId,
        },
      ];

      const { error: upsertErr } = await client
        .from('app_settings')
        .upsert(payload, { onConflict: 'key' });

      if (upsertErr) throw new Error(upsertErr.message);

      await recordAdminAuditLog(client, {
        actorId: userId,
        action: 'settings_updated',
        entityType: 'app_settings',
        entityId: 'global',
        details: {
          updated_keys: EDITABLE_KEYS,
          telegram_enabled: form.telegram_enabled,
          default_post_language: form.default_post_language,
          scoring_thresholds: form.scoring_thresholds,
        },
      });

      onBrandNameUpdate(form.brand_name.trim());
      showToast('Đã lưu cài đặt. Thay đổi có hiệu lực từ lượt chạy kế tiếp.', 'success');
    } catch (err) {
      showToast(err instanceof Error ? err.message : 'Không lưu được cài đặt.', 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="stack">
      <div className="page-header">
        <div>
          <h1 className="page-title">Cài đặt hệ thống</h1>
          <p className="page-subtitle">
            Quản lý cấu hình runtime lưu trong bảng <span className="mono">app_settings</span>.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-sm"
          onClick={() => void loadSettings()}
          disabled={loading}
        >
          <RefreshCw size={16} /> Tải lại
        </button>
      </div>

      <div className="banner banner-info">
        <Info size={18} style={{ flexShrink: 0, marginTop: 2 }} />
        <div className="stack" style={{ gap: 4 }}>
          <div>
            <strong>Lưu ý hiệu lực:</strong> Thay đổi có hiệu lực từ lượt chạy kế tiếp.
          </div>
          <div className="row" style={{ gap: 6 }}>
            <Clock size={14} />
            <span>
              Lịch thu thập <span className="mono">7 * * * *</span> (UTC) cấu hình trong{' '}
              <span className="mono">.github/workflows/news_bot.yml</span>.
            </span>
          </div>
        </div>
      </div>

      {error && (
        <div className="banner banner-error" role="alert">
          Lỗi tải cài đặt: {error}
        </div>
      )}

      {loading ? (
        <div className="card skeleton" style={{ height: 320 }} />
      ) : (
        <form className="card stack" onSubmit={(e) => void handleSave(e)}>
          <div className="grid-2">
            <label className="field">
              <span className="field-label">Tên thương hiệu (brand_name)</span>
              <input
                type="text"
                className="input"
                value={form.brand_name}
                onChange={(e) => setForm((p) => ({ ...p, brand_name: e.target.value }))}
                required
              />
            </label>

            <label className="field">
              <span className="field-label">Ngôn ngữ bài X mặc định (default_post_language)</span>
              <select
                className="select"
                value={form.default_post_language}
                onChange={(e) =>
                  setForm((p) => ({
                    ...p,
                    default_post_language: e.target.value as 'en' | 'vi' | 'bilingual',
                  }))
                }
              >
                <option value="en">Tiếng Anh (en — Mặc định)</option>
                <option value="vi">Tiếng Việt (vi)</option>
                <option value="bilingual">Song ngữ (bilingual)</option>
              </select>
            </label>
          </div>

          <div className="grid-2">
            <div className="card-elevated row-between">
              <div>
                <div style={{ fontWeight: 600 }}>Bật gửi Telegram (telegram_enabled)</div>
                <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  Chỉ gửi khi không chạy dry-run và có token/chat hợp lệ.
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={form.telegram_enabled}
                aria-label="Bật gửi Telegram"
                className="switch-btn"
                onClick={() => setForm((p) => ({ ...p, telegram_enabled: !p.telegram_enabled }))}
              >
                <span className={`switch-track ${form.telegram_enabled ? 'on' : ''}`}>
                  <span className="switch-thumb" />
                </span>
                <span style={{ fontSize: 13 }}>{form.telegram_enabled ? 'Bật' : 'Tắt'}</span>
              </button>
            </div>

            <div className="card-elevated row-between">
              <div>
                <div style={{ fontWeight: 600 }}>Bật Daily Recap (daily_recap_enabled)</div>
                <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
                  Tổng kết top tin cuối ngày tối đa 1 lần/ngày.
                </div>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={form.daily_recap_enabled}
                aria-label="Bật Daily Recap"
                className="switch-btn"
                onClick={() =>
                  setForm((p) => ({ ...p, daily_recap_enabled: !p.daily_recap_enabled }))
                }
              >
                <span className={`switch-track ${form.daily_recap_enabled ? 'on' : ''}`}>
                  <span className="switch-thumb" />
                </span>
                <span style={{ fontSize: 13 }}>{form.daily_recap_enabled ? 'Bật' : 'Tắt'}</span>
              </button>
            </div>
          </div>

          <div className="grid-2">
            <label className="field">
              <span className="field-label">Giờ gửi Daily Recap (Asia/Ho_Chi_Minh, 0–23)</span>
              <input
                type="number"
                min={0}
                max={23}
                className="input"
                value={form.daily_recap_hour_local}
                onChange={(e) =>
                  setForm((p) => ({
                    ...p,
                    daily_recap_hour_local: Math.min(23, Math.max(0, Number(e.target.value))),
                  }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Số tin Telegram tối đa / lượt (max_notifications_per_run)</span>
              <input
                type="number"
                min={0}
                max={100}
                className="input"
                value={form.max_notifications_per_run}
                onChange={(e) =>
                  setForm((p) => ({
                    ...p,
                    max_notifications_per_run: Math.max(0, Number(e.target.value)),
                  }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Số tin Telegram tối đa / ngày (max_notifications_per_day)</span>
              <input
                type="number"
                min={0}
                max={500}
                className="input"
                value={form.max_notifications_per_day}
                onChange={(e) =>
                  setForm((p) => ({
                    ...p,
                    max_notifications_per_day: Math.max(0, Number(e.target.value)),
                  }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Số lượt gọi AI tối đa / lượt (max_ai_calls_per_run)</span>
              <input
                type="number"
                min={0}
                max={500}
                className="input"
                value={form.max_ai_calls_per_run}
                onChange={(e) =>
                  setForm((p) => ({
                    ...p,
                    max_ai_calls_per_run: Math.max(0, Number(e.target.value)),
                  }))
                }
              />
            </label>

            <label className="field">
              <span className="field-label">Số lượt gọi AI tối đa / ngày (max_ai_calls_per_day)</span>
              <input
                type="number"
                min={0}
                max={5000}
                className="input"
                value={form.max_ai_calls_per_day}
                onChange={(e) =>
                  setForm((p) => ({
                    ...p,
                    max_ai_calls_per_day: Math.max(0, Number(e.target.value)),
                  }))
                }
              />
            </label>
          </div>

          <div className="card-elevated stack">
            <strong style={{ fontSize: 14 }}>Ngưỡng chấm điểm chất lượng (scoring_thresholds)</strong>
            <div className="grid-2" style={{ gap: 10 }}>
              <label className="field">
                <span className="field-label">Breaking tối thiểu (breaking_min)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  className="input"
                  value={form.scoring_thresholds.breaking_min}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      scoring_thresholds: {
                        ...p.scoring_thresholds,
                        breaking_min: Number(e.target.value),
                      },
                    }))
                  }
                />
              </label>

              <label className="field">
                <span className="field-label">Đủ chuẩn gửi Telegram (telegram_min)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  className="input"
                  value={form.scoring_thresholds.telegram_min}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      scoring_thresholds: {
                        ...p.scoring_thresholds,
                        telegram_min: Number(e.target.value),
                      },
                    }))
                  }
                />
              </label>

              <label className="field">
                <span className="field-label">Hiển thị trên Dashboard (dashboard_min)</span>
                <input
                  type="number"
                  min={0}
                  max={100}
                  className="input"
                  value={form.scoring_thresholds.dashboard_min}
                  onChange={(e) =>
                    setForm((p) => ({
                      ...p,
                      scoring_thresholds: {
                        ...p.scoring_thresholds,
                        dashboard_min: Number(e.target.value),
                      },
                    }))
                  }
                />
              </label>
            </div>
          </div>

          <button type="submit" className="btn btn-primary" disabled={saving}>
            <Save size={16} />
            {saving ? 'Đang lưu...' : 'Lưu cài đặt'}
          </button>
        </form>
      )}

      <AccountSecurityPanel
        client={client}
        userId={userId}
        adminEmail={adminEmail}
        adminRole={adminRole}
      />
    </div>
  );
}
