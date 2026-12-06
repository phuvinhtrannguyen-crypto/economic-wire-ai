import type {
  AuditStatus,
  DraftStatus,
  NotificationStatus,
  RunStatus,
  TrustTier,
  VerificationStatus,
} from '../types/database';
import {
  AUDIT_STATUS_LABELS,
  DRAFT_STATUS_LABELS,
  NOTIFICATION_STATUS_LABELS,
  RUN_STATUS_LABELS,
  TRUST_TIER_LABELS,
  VERIFICATION_LABELS,
} from '../utils/formatters';

export function VerificationBadge({ status }: { status: VerificationStatus }) {
  const cls =
    status === 'verified'
      ? 'badge-emerald'
      : status === 'conflicting'
        ? 'badge-rose'
        : status === 'needs_review'
          ? 'badge-amber'
          : 'badge-slate';
  return <span className={`badge ${cls}`}>{VERIFICATION_LABELS[status] ?? status}</span>;
}

export function DraftStatusBadge({ status }: { status: DraftStatus }) {
  const cls =
    status === 'approved' || status === 'published_manual'
      ? 'badge-emerald'
      : status === 'ready'
        ? 'badge-cyan'
        : status === 'needs_review'
          ? 'badge-amber'
          : status === 'rejected'
            ? 'badge-rose'
            : 'badge-slate';
  return <span className={`badge ${cls}`}>{DRAFT_STATUS_LABELS[status] ?? status}</span>;
}

export function RunStatusBadge({ status }: { status: RunStatus }) {
  const cls =
    status === 'succeeded'
      ? 'badge-emerald'
      : status === 'partial'
        ? 'badge-amber'
        : status === 'failed'
          ? 'badge-rose'
          : 'badge-cyan';
  return <span className={`badge ${cls}`}>{RUN_STATUS_LABELS[status] ?? status}</span>;
}

export function NotificationStatusBadge({ status }: { status: NotificationStatus }) {
  const cls =
    status === 'sent'
      ? 'badge-emerald'
      : status === 'delivery_unknown'
        ? 'badge-amber'
        : status === 'failed'
          ? 'badge-rose'
          : status === 'pending' || status === 'leased'
            ? 'badge-cyan'
            : 'badge-slate';
  return (
    <span className={`badge ${cls}`}>{NOTIFICATION_STATUS_LABELS[status] ?? status}</span>
  );
}

export function AuditStatusBadge({ status }: { status: AuditStatus }) {
  const cls =
    status === 'passed'
      ? 'badge-emerald'
      : status === 'failed'
        ? 'badge-rose'
        : status === 'pending'
          ? 'badge-amber'
          : 'badge-slate';
  return <span className={`badge ${cls}`}>{AUDIT_STATUS_LABELS[status] ?? status}</span>;
}

export function TrustTierBadge({ tier }: { tier: TrustTier }) {
  const cls =
    tier === 'official_primary'
      ? 'badge-cyan'
      : tier === 'reputable_media'
        ? 'badge-emerald'
        : 'badge-slate';
  return <span className={`badge ${cls}`}>{TRUST_TIER_LABELS[tier] ?? tier}</span>;
}

export function ScoreBadge({ score, isBreaking }: { score: number; isBreaking?: boolean }) {
  const cls = isBreaking || score >= 90 ? 'badge-rose' : score >= 70 ? 'badge-cyan' : 'badge-slate';
  return (
    <span className={`badge ${cls}`}>
      {isBreaking ? 'BREAKING · ' : ''}
      {score}/100
    </span>
  );
}
