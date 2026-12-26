import { useEffect, useMemo, useState } from 'react';
import type { M3KlineBar } from '../m3Types';

export interface KlineTradeMarker {
  symbol: string;
  name: string;
  statusLabel: string;
  signalDate?: string;
  pubDate?: string;
  entryDate: string;
  entryPx: number;
  exitDate?: string;
  exitPx?: number;
  holdDays?: number;
  netRetPct?: number;
  reason?: string;
}

interface Props {
  bars: M3KlineBar[];
  marker: KlineTradeMarker;
  stopPctLabel?: number;
}

const REASON_LABELS: Record<string, string> = {
  BREADTH_NORM: '宽度修复止盈',
  VAL_TARGET_22: '估值修复+22%止盈',
  B60_WARM_18: '宽度回暖+18%止盈',
  RANK_ROTATE: '排名轮出',
  REGIME_EXIT: '大盘关门避险',
  THESIS_INVALID: '基本面/ST证伪',
  TREND_RANK_ROTATE: '趋势排名轮出',
  TREND_REGIME_EXIT: '趋势关门避险',
  TREND_THESIS_INVALID: '趋势基本面/ST证伪',
  TREND_CATASTROPHIC_STOP: '趋势极端-18%熔断',
  PANIC_HARVEST_60: '冰点宽度60%收割',
  PANIC_THESIS_INVALID: '冰点基本面/ST证伪',
  PANIC_CATASTROPHIC_STOP: '冰点极端-18%熔断',
  MAX_HOLD: '到期退出',
  DELIST: '退市清算',
};

export function StockKlineChart({ bars, marker, stopPctLabel = 25 }: Props) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [pinnedIdx, setPinnedIdx] = useState<number | null>(null);

  useEffect(() => {
    setHoverIdx(null);
    setPinnedIdx(null);
  }, [marker.symbol, marker.entryDate, marker.exitDate, bars]);
  const reasonLabel = (r: string) =>
    r === 'CATASTROPHIC_STOP' ? `极端-${stopPctLabel}%熔断` : (REASON_LABELS[r] || r);

  const layout = useMemo(() => {
    if (!bars || bars.length === 0) return null;
    const width = 820;
    const height = 340;
    const padL = 56;
    const padR = 18;
    const padT = 30;
    const priceH = 210;
    const gap = 16;
    const volTop = padT + priceH + gap;
    const volH = 56;
    const plotW = width - padL - padR;

    let minP = Infinity;
    let maxP = -Infinity;
    let maxV = 0;
    for (const b of bars) {
      if (b[3] < minP) minP = b[3];
      if (b[2] > maxP) maxP = b[2];
      if (b[6] != null) {
        if (b[6] < minP) minP = b[6];
        if (b[6] > maxP) maxP = b[6];
      }
      if (b[5] > maxV) maxV = b[5];
    }
    if (marker.entryPx > 0) {
      minP = Math.min(minP, marker.entryPx);
      maxP = Math.max(maxP, marker.entryPx);
    }
    if (marker.exitPx && marker.exitPx > 0) {
      minP = Math.min(minP, marker.exitPx);
      maxP = Math.max(maxP, marker.exitPx);
    }
    const span = Math.max(maxP - minP, minP * 0.04, 0.05);
    minP -= span * 0.08;
    maxP += span * 0.12;
    const pSpan = maxP - minP;

    const step = plotW / Math.max(bars.length, 1);
    const candleW = Math.max(2.4, Math.min(11, step * 0.66));
    const xAt = (idx: number) => padL + step * (idx + 0.5);
    const yPrice = (p: number) => padT + ((maxP - p) / pSpan) * priceH;
    const yVol = (v: number) => (maxV > 0 ? volTop + volH - (v / maxV) * volH : volTop + volH);

    const entryIdx = bars.findIndex((b) => b[0] >= marker.entryDate);
    const exitIdx = marker.exitDate ? bars.findIndex((b) => b[0] >= marker.exitDate!) : -1;

    const maPts: string[] = [];
    bars.forEach((b, idx) => {
      if (b[6] != null && Number.isFinite(b[6])) {
        maPts.push(`${maPts.length === 0 ? 'M' : 'L'}${xAt(idx).toFixed(1)},${yPrice(b[6]).toFixed(1)}`);
      }
    });

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => minP + pSpan * t);
    const xTickIndices: number[] = [];
    const tickCount = Math.min(6, bars.length);
    for (let k = 0; k < tickCount; k++) {
      xTickIndices.push(Math.round((k * (bars.length - 1)) / Math.max(1, tickCount - 1)));
    }

    return {
      width,
      height,
      padL,
      padR,
      padT,
      priceH,
      volTop,
      volH,
      plotW,
      step,
      candleW,
      xAt,
      yPrice,
      yVol,
      entryIdx,
      exitIdx,
      maPath: maPts.join(' '),
      yTicks,
      xTickIndices,
      maxV,
    };
  }, [bars, marker]);

  if (!bars || bars.length === 0 || !layout) {
    return <div className="m3-empty-kline">暂无该笔交易的 K 线缓存数据</div>;
  }

  const chosenIdx = pinnedIdx != null ? pinnedIdx : hoverIdx;
  const activeIdx = chosenIdx != null && chosenIdx >= 0 && chosenIdx < bars.length ? chosenIdx : bars.length - 1;
  const activeBar = bars[activeIdx];
  const prevClose = activeIdx > 0 ? bars[activeIdx - 1][4] : activeBar[1];
  const barChgPct = prevClose > 0 ? ((activeBar[4] / prevClose - 1) * 100) : 0;

  const isWin = marker.netRetPct != null && marker.netRetPct >= 0;

  const idxFromClientX = (svg: SVGSVGElement, clientX: number): number | null => {
    const rect = svg.getBoundingClientRect();
    const relX = ((clientX - rect.left) / Math.max(rect.width, 1)) * layout.width;
    const idx = Math.floor((relX - layout.padL) / layout.step);
    if (idx >= 0 && idx < bars.length) return idx;
    return null;
  };

  const handlePointerMove = (e: React.PointerEvent<SVGSVGElement>) => {
    if (pinnedIdx != null) return;
    const idx = idxFromClientX(e.currentTarget, e.clientX);
    if (idx != null) setHoverIdx(idx);
  };

  const handleClick = (e: React.MouseEvent<SVGSVGElement>) => {
    const idx = idxFromClientX(e.currentTarget, e.clientX);
    if (idx == null) return;
    setPinnedIdx((prev) => (prev === idx ? null : idx));
  };

  return (
    <div className="m3-kline-card">
      <div className="m3-kline-head">
        <div>
          <div className="m3-kline-title">
            <strong>{marker.name}</strong>
            <span className="m3-code-pill tabular">{marker.symbol.replace(/^(sh|sz)\./, '')}</span>
            <span className={`m3-status-badge ${marker.exitDate ? (isWin ? 'win' : 'loss') : 'live'}`}>
              {marker.statusLabel}
            </span>
            {marker.reason && (
              <span className="m3-reason-pill">{reasonLabel(marker.reason)}</span>
            )}
          </div>
          <div className="m3-kline-meta tabular">
            买入：{marker.entryDate} ¥{marker.entryPx.toFixed(2)}
            {marker.exitDate && marker.exitPx != null && (
              <>
                {' '}· 卖出：{marker.exitDate} ¥{marker.exitPx.toFixed(2)}
              </>
            )}
            {marker.holdDays != null && <> · 持仓 {marker.holdDays} 天</>}
            {marker.pubDate && <> · 财报公布 {marker.pubDate}</>}
            {marker.signalDate && <> · 信号日 {marker.signalDate}</>}
          </div>
        </div>
        {marker.netRetPct != null && (
          <div className={`m3-kline-ret tabular ${isWin ? 'up' : 'down'}`}>
            {marker.netRetPct >= 0 ? '+' : ''}
            {marker.netRetPct.toFixed(2)}%
          </div>
        )}
      </div>

      <div className="m3-kline-ohlc tabular">
        <span>{activeBar[0]}</span>
        <span>开 {activeBar[1].toFixed(2)}</span>
        <span>高 {activeBar[2].toFixed(2)}</span>
        <span>低 {activeBar[3].toFixed(2)}</span>
        <span className={barChgPct >= 0 ? 'up' : 'down'}>
          收 {activeBar[4].toFixed(2)} ({barChgPct >= 0 ? '+' : ''}{barChgPct.toFixed(2)}%)
        </span>
        <span className="ma20-tag">MA20 {activeBar[6] != null ? activeBar[6].toFixed(2) : '—'}</span>
        <span>量 {(activeBar[5] / 10000).toFixed(1)}万股</span>
      </div>

      <div className="m3-kline-svg-wrap">
        <svg
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          className="m3-kline-svg"
          onPointerMove={handlePointerMove}
          onClick={handleClick}
          onPointerLeave={() => setHoverIdx(null)}
          role="img"
          aria-label={`${marker.name} K线与买卖点图`}
        >
          {/* Horizontal grid lines */}
          {layout.yTicks.map((val, idx) => {
            const y = layout.yPrice(val);
            return (
              <g key={idx}>
                <line x1={layout.padL} x2={layout.width - layout.padR} y1={y} y2={y} stroke="#EAE5D9" strokeWidth="0.85" strokeDasharray="2,3" />
                <text x={layout.padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#86847C" className="tabular">
                  {val.toFixed(2)}
                </text>
              </g>
            );
          })}

          {/* Shaded holding period */}
          {layout.entryIdx >= 0 && (
            <rect
              x={layout.xAt(layout.entryIdx) - layout.step * 0.4}
              y={layout.padT}
              width={Math.max(
                layout.step * 0.8,
                (layout.xAt(layout.exitIdx >= 0 ? layout.exitIdx : bars.length - 1) -
                  layout.xAt(layout.entryIdx) +
                  layout.step * 0.8)
              )}
              height={layout.priceH}
              fill="rgba(201, 100, 66, 0.07)"
            />
          )}

          {/* Entry & Exit reference dashed price lines */}
          {layout.entryIdx >= 0 && (
            <line
              x1={layout.padL}
              x2={layout.width - layout.padR}
              y1={layout.yPrice(marker.entryPx)}
              y2={layout.yPrice(marker.entryPx)}
              stroke="#B83A2D"
              strokeWidth="1"
              strokeDasharray="4,3"
              opacity="0.65"
            />
          )}
          {layout.exitIdx >= 0 && marker.exitPx != null && marker.exitPx > 0 && (
            <line
              x1={layout.padL}
              x2={layout.width - layout.padR}
              y1={layout.yPrice(marker.exitPx)}
              y2={layout.yPrice(marker.exitPx)}
              stroke="#3E5C76"
              strokeWidth="1"
              strokeDasharray="4,3"
              opacity="0.65"
            />
          )}

          {/* Candles (A-share Red up, Green down) */}
          {bars.map((b, idx) => {
            const x = layout.xAt(idx);
            const [, o, h, l, c, v] = b;
            const up = c >= o;
            const color = up ? '#B83A2D' : '#2D6A4F';
            const topY = layout.yPrice(Math.max(o, c));
            const botY = layout.yPrice(Math.min(o, c));
            const bodyH = Math.max(1.4, botY - topY);
            const volY = layout.yVol(v);
            return (
              <g key={b[0]}>
                <line x1={x} x2={x} y1={layout.yPrice(h)} y2={layout.yPrice(l)} stroke={color} strokeWidth="1.1" />
                <rect
                  x={x - layout.candleW / 2}
                  y={topY}
                  width={layout.candleW}
                  height={bodyH}
                  fill={up ? '#B83A2D' : '#2D6A4F'}
                  rx="0.5"
                />
                <rect
                  x={x - layout.candleW / 2}
                  y={volY}
                  width={layout.candleW}
                  height={Math.max(0.8, layout.volTop + layout.volH - volY)}
                  fill={up ? 'rgba(184,58,45,0.36)' : 'rgba(45,106,79,0.36)'}
                />
              </g>
            );
          })}

          {/* MA20 Curve */}
          {layout.maPath && (
            <path d={layout.maPath} fill="none" stroke="#3E5C76" strokeWidth="1.5" opacity="0.9" />
          )}

          {/* Buy Marker (B) */}
          {layout.entryIdx >= 0 && (() => {
            const bx = layout.xAt(layout.entryIdx);
            const by = Math.min(layout.padT + layout.priceH - 18, layout.yPrice(bars[layout.entryIdx][3]) + 6);
            return (
              <g>
                <polygon points={`${bx},${by - 2} ${bx - 5},${by + 7} ${bx + 5},${by + 7}`} fill="#B83A2D" />
                <rect x={bx - 19} y={by + 8} width="38" height="17" rx="4" fill="#B83A2D" />
                <text x={bx} y={by + 20} textAnchor="middle" fontSize="10" fontWeight="700" fill="#fff">
                  B 买
                </text>
              </g>
            );
          })()}

          {/* Sell Marker (S) */}
          {layout.exitIdx >= 0 && (() => {
            const sx = layout.xAt(layout.exitIdx);
            const sy = Math.max(layout.padT + 20, layout.yPrice(bars[layout.exitIdx][2]) - 6);
            return (
              <g>
                <polygon points={`${sx},${sy + 2} ${sx - 5},${sy - 7} ${sx + 5},${sy - 7}`} fill="#3E5C76" />
                <rect x={sx - 19} y={sy - 25} width="38" height="17" rx="4" fill="#3E5C76" />
                <text x={sx} y={sy - 13} textAnchor="middle" fontSize="10" fontWeight="700" fill="#fff">
                  S 卖
                </text>
              </g>
            );
          })()}

          {/* Crosshair */}
          {(pinnedIdx != null || hoverIdx != null) && (
            <line
              x1={layout.xAt(activeIdx)}
              x2={layout.xAt(activeIdx)}
              y1={layout.padT}
              y2={layout.volTop + layout.volH}
              stroke={pinnedIdx != null ? '#3D3929' : '#86847C'}
              strokeWidth={pinnedIdx != null ? '1.1' : '0.9'}
              strokeDasharray={pinnedIdx != null ? 'none' : '3,3'}
            />
          )}

          {/* X-axis dates */}
          {layout.xTickIndices.map((idx) => (
            <text
              key={idx}
              x={layout.xAt(idx)}
              y={layout.height - 6}
              textAnchor="middle"
              fontSize="10"
              fill="#86847C"
              className="tabular"
            >
              {bars[idx][0].slice(2)}
            </text>
          ))}
          <rect x={0} y={0} width={layout.width} height={layout.height} fill="transparent" style={{ cursor: 'crosshair' }} />
        </svg>
      </div>
      <div className="board-legend-row">
        <span><i style={{ background: '#B83A2D' }} /> 阳线 / B 买入点</span>
        <span><i style={{ background: '#2D6A4F' }} /> 阴线</span>
        <span><i style={{ background: '#3E5C76' }} /> MA20 均线 / S 卖出点</span>
        <span><i style={{ background: 'rgba(201,100,66,0.28)' }} /> 持仓区间（入场价同口径复权对齐）</span>
      </div>
    </div>
  );
}
