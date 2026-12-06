import { useState } from 'react';

export interface ChartPoint {
  key: string;
  label: string;
  totalDrafts: number;
  verifiedDrafts: number;
  sentTelegram: number;
}

interface OverviewSvgChartProps {
  points: ChartPoint[];
}

export function OverviewSvgChart({ points }: OverviewSvgChartProps) {
  const [activeIndex, setActiveIndex] = useState<number | null>(
    points.length > 0 ? points.length - 1 : null,
  );

  if (points.length === 0) {
    return (
      <div className="empty-state">
        Chưa đủ dữ liệu lượt chạy hoặc bản tin để vẽ biểu đồ theo ngày Việt Nam.
      </div>
    );
  }

  const width = 640;
  const height = 220;
  const padLeft = 36;
  const padRight = 16;
  const padTop = 18;
  const padBottom = 34;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const maxVal = Math.max(
    4,
    ...points.map((p) => Math.max(p.totalDrafts, p.verifiedDrafts, p.sentTelegram)),
  );
  const slotW = plotW / points.length;
  const barW = Math.min(22, Math.max(8, slotW * 0.34));
  const selected =
    activeIndex !== null && points[activeIndex] ? points[activeIndex] : points[points.length - 1];

  return (
    <div className="stack">
      <div className="row-between" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
        <div className="row" style={{ gap: 14 }}>
          <span className="row" style={{ gap: 6 }}>
            <span
              style={{
                width: 10,
                height: 10,
                borderRadius: 2,
                background: '#38BDF8',
                display: 'inline-block',
              }}
            />
            Bản tin tạo mới
          </span>
          <span className="row" style={{ gap: 6 }}>
            <span
              style={{
                width: 10,
                height: 10,
                borderRadius: 2,
                background: '#10B981',
                display: 'inline-block',
              }}
            />
            Đã xác minh (Verified)
          </span>
          <span className="row" style={{ gap: 6 }}>
            <span
              style={{
                width: 10,
                height: 2,
                background: '#F43F5E',
                display: 'inline-block',
              }}
            />
            Gửi Telegram
          </span>
        </div>

        {selected && (
          <span className="mono" style={{ color: 'var(--text-primary)' }}>
            {selected.label}: {selected.totalDrafts} tin · {selected.verifiedDrafts} verified ·{' '}
            {selected.sentTelegram} Telegram
          </span>
        )}
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        role="img"
        aria-label="Biểu đồ hoạt động bản tin theo ngày giờ Việt Nam"
        style={{ display: 'block', maxHeight: 240 }}
      >
        <title>Hoạt động bản tin theo ngày (Asia/Ho_Chi_Minh)</title>

        {[0, 0.5, 1].map((ratio) => {
          const y = padTop + plotH * (1 - ratio);
          const tickVal = Math.round(maxVal * ratio);
          return (
            <g key={ratio}>
              <line
                x1={padLeft}
                y1={y}
                x2={width - padRight}
                y2={y}
                stroke="rgba(148,163,184,0.18)"
                strokeDasharray="3 3"
              />
              <text
                x={padLeft - 8}
                y={y + 4}
                textAnchor="end"
                fontSize="10"
                fill="#94A3B8"
              >
                {tickVal}
              </text>
            </g>
          );
        })}

        {points.map((point, idx) => {
          const centerX = padLeft + slotW * idx + slotW / 2;
          const totalH = (point.totalDrafts / maxVal) * plotH;
          const verifiedH = (point.verifiedDrafts / maxVal) * plotH;
          const isSelected = activeIndex === idx;

          return (
            <g
              key={point.key}
              style={{ cursor: 'pointer' }}
              onClick={() => setActiveIndex(idx)}
              onMouseEnter={() => setActiveIndex(idx)}
            >
              {isSelected && (
                <rect
                  x={padLeft + slotW * idx + 2}
                  y={padTop}
                  width={Math.max(4, slotW - 4)}
                  height={plotH}
                  rx={4}
                  fill="rgba(56, 189, 248, 0.08)"
                />
              )}

              <rect
                x={centerX - barW - 1}
                y={padTop + plotH - totalH}
                width={barW}
                height={Math.max(2, totalH)}
                rx={3}
                fill="#38BDF8"
              />
              <rect
                x={centerX + 1}
                y={padTop + plotH - verifiedH}
                width={barW}
                height={Math.max(2, verifiedH)}
                rx={3}
                fill="#10B981"
              />

              <text
                x={centerX}
                y={height - 10}
                textAnchor="middle"
                fontSize="10"
                fill={isSelected ? '#F8FAFC' : '#94A3B8'}
              >
                {point.label}
              </text>
            </g>
          );
        })}

        {points.length > 1 && (
          <polyline
            fill="none"
            stroke="#F43F5E"
            strokeWidth="2"
            points={points
              .map((point, idx) => {
                const x = padLeft + slotW * idx + slotW / 2;
                const y = padTop + plotH - (point.sentTelegram / maxVal) * plotH;
                return `${x},${y}`;
              })
              .join(' ')}
          />
        )}

        {points.map((point, idx) => {
          const x = padLeft + slotW * idx + slotW / 2;
          const y = padTop + plotH - (point.sentTelegram / maxVal) * plotH;
          return (
            <circle
              key={`${point.key}-dot`}
              cx={x}
              cy={y}
              r={3.5}
              fill="#F43F5E"
              stroke="#080E1A"
              strokeWidth={1.5}
            />
          );
        })}
      </svg>
    </div>
  );
}
