import React, { useEffect, useId, useRef, useState } from 'react';
import * as api from '../services/api';
import { ampm } from '../timefmt';

// 🧩 The NIFTY range breakout's day chart (GET /api/options/chart): two panels on one time axis, 9:15 AM → the time exit
// (or now). Top: the strategy's own NIFTY candles, the range band, each entry's marker with a red zone to its NIFTY stop
// and a green zone to its target, the "now" dot. Bottom (after an entry): the option premium (green / red fill against the
// price paid), the bought line, the premium SL ("· on Kite" while a real SL rests there) and ≈ the premium at the NIFTY
// target / stop. A distance ladder on the right from 900 px wide; none on a phone. Before an entry only the range and
// the candles; after the day it stays as the day's replay. Refetched when the page's chart_rev changes.

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-IN'));
const f1 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-IN', { maximumFractionDigits: 1 }));
const f2 = (v) => (N(v) == null ? '—' : (+v).toFixed(2));
const inr = (v) => (N(v) == null ? '—' : `${+v > 0 ? '+' : +v < 0 ? '−' : ''}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
const mins = (hm) => (hm ? +hm.slice(0, 2) * 60 + +hm.slice(3, 5) : null);
const short = (hm) => ampm(hm).replace(/ (AM|PM)$/, '');
const C = { ok: 'var(--ok)', bad: 'var(--bad)', warn: 'var(--warn)', blue: 'var(--blue)', mut: 'var(--muted)', text: 'var(--text)' };
const LADDER_MIN = 900;

// Labels whose rows would overlap are pushed apart (at least `gap` px), keeping their order
const spread = (ys, gap, lo, hi) => {
  const o = ys.map((v, i) => ({ v, i })).sort((a, b) => a.v - b.v);
  for (let k = 1; k < o.length; k++) o[k].v = Math.max(o[k].v, o[k - 1].v + gap);
  const over = o.length ? o[o.length - 1].v - hi : 0;
  if (over > 0) o.forEach((x) => { x.v = Math.max(lo, x.v - over); });
  const out = []; o.forEach((x) => { out[x.i] = x.v; });
  return out;
};

const scale = (vals, pad) => {
  const v = vals.filter((x) => N(x) != null).map(Number);
  let lo = Math.min(...v), hi = Math.max(...v);
  const p = Math.max((hi - lo) * pad, 1);
  lo -= p; hi += p;
  return [lo, hi];
};

const niceTicks = (lo, hi, n) => {
  const raw = (hi - lo) / n, mag = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || mag * 10;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(Math.round(v * 100) / 100);
  return out;
};

export default function NrChart({ rev }) {
  const box = useRef(null);
  const [W, setW] = useState(760);
  const [c, setC] = useState(null);
  const [err, setErr] = useState('');
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(([e]) => { const w = Math.round(e.contentRect.width); if (w > 0) setW(w); });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  useEffect(() => {
    let alive = true;
    api.optionsChart().then((x) => { if (alive) { setC(x); setErr(''); } }).catch((e) => { if (alive) setErr(e.message); });
    return () => { alive = false; };
  }, [rev]);
  const ladder = W >= LADDER_MIN && !(c && c.next && !(c.trades || []).length);   // no empty ladder beside the next day's range
  const SW = ladder ? W - 200 : W;
  return <div ref={box} className="nrc">
    {!c ? <p className="muted small rempty">{err ? `Chart not loaded (${err}).` : 'Loading the chart…'}</p>
      : <div className="nrc-row"><Panels c={c} W={SW} phone={W < 600} />{ladder && <Ladder c={c} />}</div>}
  </div>;
}

function Panels({ c, W, phone }) {
  const uid = useId().replace(/:/g, '');
  const cs = c.candles || [];
  const rg = c.range && N(c.range.high) != null ? c.range : null;
  const ts = c.trades || [];
  const tr = ts.find((t) => t.state === 'open') || ts[ts.length - 1] || null;
  const nx = c.next && N(c.next.high) != null && N(c.next.low) != null ? c.next : null;   // outside market hours: the next day's range
  const sv = !nx && rg && c.saved && N(c.saved.high) != null ? c.saved : null;   // a gap day: the saved range, faint behind the moved one
  const L = 8, R = W - 46, AX = 22;
  const RD = nx ? L + (R - L) * (phone ? 0.6 : 0.5) : R, GW = phone ? 16 : 30, NX0 = RD + GW;   // the session · the closed strip · the next day
  const H1 = phone ? 250 : 300, H2 = tr ? (phone ? 190 : 210) : 0, GAP = tr ? 26 : 0;
  const H = H1 + GAP + H2 + AX;
  const m0 = mins(c.start || '09:15'), m1 = Math.max(mins(c.end || c.time_exit || '15:10'), m0 + 15);
  const x = (hm) => L + Math.min(1, Math.max(0, (mins(hm) - m0) / (m1 - m0))) * (RD - L);
  const nxX = (hm) => NX0 + Math.min(1, Math.max(0, (mins(hm) - 555) / 375)) * (R - NX0);   // 9:15 → 3:30 of the next day
  const cm = +c.candle_min || 3;
  const step = (RD - L) * cm / (m1 - m0);
  // the top panel
  const v1 = [...cs.flatMap((k) => [k.h, k.l]), ...(rg ? [rg.high, rg.low] : []), ...ts.flatMap((t) => [t.stop_lvl, t.target_lvl, t.nifty_in]), ...(nx ? [nx.high, nx.low] : []),
    ...(sv ? [sv.high, sv.low].filter((v) => Math.abs(v - (rg.high + rg.low) / 2) < 260) : [])];
  if (!cs.length && !rg && !nx) return <p className="muted small rempty">No candles yet · the chart fills from 9:15 AM ({c.day_label}).</p>;
  const [lo1, hi1] = scale(v1.length ? v1 : [0, 1], 0.06);
  const T1 = 22, B1 = H1 - 6;
  const y1 = (v) => T1 + (hi1 - v) / (hi1 - lo1) * (B1 - T1);
  const now = c.now && N(c.now.spot) != null ? c.now : null;
  const xEnd = (t) => (t.exit_e ? x(t.exit_e) : x(c.end));
  // the bottom panel
  const T2 = H1 + GAP + 18, B2 = H1 + GAP + H2 - 6;
  const ser = (tr?.series || []).filter((p) => N(p[1]) != null);
  const v2 = tr ? [...ser.map((p) => p[1]), tr.entry_px, tr.prem_stop, tr.prem_at_target, tr.prem_at_stop] : [];
  const [lo2, hi2] = tr ? scale(v2, 0.08) : [0, 1];
  const y2 = (v) => T2 + (hi2 - v) / (hi2 - lo2) * (B2 - T2);
  const line = ser.map((p) => `${x(p[0]).toFixed(1)},${y2(p[1]).toFixed(1)}`).join(' ');
  const area = ser.length > 1 ? `${x(ser[0][0]).toFixed(1)},${y2(tr.entry_px).toFixed(1)} ${line} ${x(ser[ser.length - 1][0]).toFixed(1)},${y2(tr.entry_px).toFixed(1)}` : '';
  const last = ser[ser.length - 1];
  // the time axis
  const nt = Math.max(2, Math.round((phone ? 4 : 10) * (RD - L) / (R - L)));
  const every = (m1 - m0) / nt > 60 ? 120 : (m1 - m0) / nt > 30 ? 60 : (m1 - m0) / nt > 15 ? 30 : 15;
  const xt = [];
  for (let m = Math.ceil(m0 / every) * every; m <= m1; m += every) xt.push(`${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`);
  const fs = phone ? 10 : 10.5;
  const lab = (t, which) => {                               // the level labels of a trade, kept apart
    const items = which === 1
      ? [[t.stop_lvl, C.bad, `NIFTY stop ${f0(t.stop_lvl)}  ${t.side === 'CE' ? '−' : '+'}${f0(t.stop_pts)}`], [t.target_lvl, C.ok, `NIFTY target ${f0(t.target_lvl)}  ${t.side === 'CE' ? '+' : '−'}${f0(t.target_pts)}`]]
      : [[t.prem_at_target, C.ok, `≈${f0(t.prem_at_target)} at NIFTY target`], [t.prem_at_stop, C.bad, `≈${f0(t.prem_at_stop)} at NIFTY stop`],
        [t.prem_stop, C.bad, `premium SL ${f2(t.prem_stop)}${t.sl_on_kite ? ' · on Kite' : ''}`]];
    return items;
  };
  const top2 = tr ? lab(tr, 2) : [];
  const top2y = spread(top2.map(([v]) => y2(v) - 4), 12, T2 + 8, B2 - 2);
  return <svg className="gd-chart nrc-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="NIFTY 3-minute candles and the option premium">
    <text x={L} y={14} fontSize="12" style={{ fill: C.text }}>NIFTY · {cm}-min{c.live ? '' : ` · ${c.day_label}`}</text>
    {niceTicks(lo1, hi1, phone ? 4 : 5).map((v) => <g key={`a${v}`}><line x1={L} x2={R} y1={y1(v)} y2={y1(v)} style={{ stroke: 'var(--rowline)' }} />
      <text x={W - 4} y={y1(v) + 3.5} textAnchor="end" fontSize={fs} style={{ fill: C.mut }}>{f0(v)}</text></g>)}
    {sv && [sv.high, sv.low].filter((v) => v >= lo1 && v <= hi1).map((v, i) => <g key={`sv${i}`}>
      <line x1={L} x2={RD} y1={y1(v)} y2={y1(v)} style={{ stroke: C.mut }} strokeOpacity={0.55} strokeDasharray="2 4" />
      <text x={RD - 4} y={y1(v) - 3} textAnchor="end" fontSize={fs - 0.5} style={{ fill: C.mut }}>saved {i ? 'low' : 'high'} {f0(v)}</text></g>)}
    {rg && <><rect x={L} y={y1(rg.high)} width={RD - L} height={Math.max(1, y1(rg.low) - y1(rg.high))} style={{ fill: C.blue, fillOpacity: nx ? 0.05 : 0.09 }} />
      <line x1={L} x2={RD} y1={y1(rg.high)} y2={y1(rg.high)} style={{ stroke: C.blue }} strokeOpacity={nx ? 0.6 : 1} strokeDasharray="5 4" />
      <line x1={L} x2={RD} y1={y1(rg.low)} y2={y1(rg.low)} style={{ stroke: C.blue }} strokeOpacity={nx ? 0.6 : 1} strokeDasharray="5 4" />
      <text x={L + 4} y={y1(rg.high) - 4} fontSize={fs} style={{ fill: C.blue }}>{nx ? (phone ? `${c.day_label.split(' ')[0]} range` : `${c.day_label.split(' ')[0]} range ${f0(rg.low)}–${f0(rg.high)}`) : `${sv ? 'gap range' : 'range'} high ${f0(rg.high)}`}</text>
      {!nx && <text x={L + 4} y={y1(rg.low) - 4} fontSize={fs} style={{ fill: C.blue }}>range low {f0(rg.low)}</text>}</>}
    {nx && <NextBand nx={nx} c={c} cs={cs} x={x} nxX={nxX} y1={y1} step={step} RD={RD} NX0={NX0} R={R} T1={T1} B1={B1} fs={fs} phone={phone} uid={uid} />}
    {ts.map((t) => {
      const x0 = x(t.signal_e), x1 = xEnd(t);
      const [s, g] = lab(t, 1);
      const ly = spread([y1(s[0]) - 4, y1(g[0]) + 12], 12, T1 + 8, B1 - 2);
      return <g key={`z${t.id}`}>
        <rect x={x0} y={Math.min(y1(t.nifty_in), y1(t.stop_lvl))} width={Math.max(1, x1 - x0)} height={Math.abs(y1(t.stop_lvl) - y1(t.nifty_in))} style={{ fill: C.bad, fillOpacity: 0.1 }} />
        <rect x={x0} y={Math.min(y1(t.nifty_in), y1(t.target_lvl))} width={Math.max(1, x1 - x0)} height={Math.abs(y1(t.target_lvl) - y1(t.nifty_in))} style={{ fill: C.ok, fillOpacity: 0.1 }} />
        <line x1={x0} x2={x1} y1={y1(t.stop_lvl)} y2={y1(t.stop_lvl)} style={{ stroke: C.bad }} strokeWidth="1.5" />
        <line x1={x0} x2={x1} y1={y1(t.target_lvl)} y2={y1(t.target_lvl)} style={{ stroke: C.ok }} strokeWidth="1.5" />
        <line x1={x0} x2={x1} y1={y1(t.nifty_in)} y2={y1(t.nifty_in)} style={{ stroke: C.text }} strokeOpacity="0.6" strokeDasharray="2 3" />
        <text x={x1 - 4} y={ly[0]} textAnchor="end" fontSize={fs} style={{ fill: C.bad }}>{s[2]}</text>
        <text x={x1 - 4} y={ly[1]} textAnchor="end" fontSize={fs} style={{ fill: C.ok }}>{g[2]}</text>
      </g>;
    })}
    {cs.map((k) => {
      const cx = x(k.t) + step / 2, up = k.c >= k.o, col = up ? C.ok : C.bad, bw = Math.max(1.5, Math.min(8, step * 0.62));
      return <g key={k.t}><line x1={cx} x2={cx} y1={y1(k.h)} y2={y1(k.l)} style={{ stroke: col }} />
        <rect x={cx - bw / 2} y={y1(Math.max(k.o, k.c))} width={bw} height={Math.max(1, Math.abs(y1(k.o) - y1(k.c)))} style={{ fill: col }} /></g>;
    })}
    {ts.map((t) => {
      const ex = x(t.signal_e), ey = y1(t.nifty_in), dn = t.side === 'PE';
      const tx = Math.min(Math.max(ex - (phone ? 70 : 150), L + 2), RD - 150), ty = dn ? Math.min(ey + 44, B1 - 16) : Math.max(ey - 40, T1 + 12);
      return <g key={`m${t.id}`}>
        <path d={dn ? `M${ex - 6},${ey - 10} L${ex + 6},${ey - 10} L${ex},${ey} Z` : `M${ex - 6},${ey + 10} L${ex + 6},${ey + 10} L${ex},${ey} Z`} style={{ fill: C.warn }} />
        {!phone && <line x1={tx + 60} y1={dn ? ty - 12 : ty + 6} x2={ex - 3} y2={dn ? ey + 2 : ey - 2} style={{ stroke: C.warn }} />}
        <text x={tx} y={ty} fontSize={fs} style={{ fill: C.warn }}>{t.n > 1 ? `entry ${t.n} · ` : ''}{t.side} entry{t.mode === 'real' ? ' · REAL' : ''}</text>
        <text x={tx} y={ty + 12} fontSize={fs} style={{ fill: C.warn }}>{t.entry_t} close {f0(t.nifty_in)}</text>
        {t.exit_e && N(t.nifty_out) != null && <><circle cx={x(t.exit_e)} cy={y1(t.nifty_out)} r="5" fill="none" strokeWidth="2" style={{ stroke: t.why === 'target' ? C.ok : C.bad }} />
          <text x={x(t.exit_e) - 6} y={y1(t.nifty_out) + (dn ? -9 : 16)} textAnchor="end" fontSize={fs} style={{ fill: t.why === 'target' ? C.ok : C.bad }}>{t.exit_t} {t.why}</text></>}
      </g>;
    })}
    {c.back_inside && c.back_inside.e && <text x={x(c.back_inside.e)} y={B1 - 4} fontSize={fs} textAnchor={x(c.back_inside.e) > W / 2 ? 'end' : 'start'} style={{ fill: C.mut }}>back inside {c.back_inside.t}</text>}
    {now && <><circle cx={x(now.e)} cy={y1(now.spot)} r="4.5" style={{ fill: C.text, stroke: 'var(--panel)' }} strokeWidth="1.5" />
      <text x={x(now.e) - 8} y={y1(now.spot) + 14} textAnchor="end" fontSize={fs} style={{ fill: C.text }}>now {f0(now.spot)}</text></>}
    {tr && <g>
      <text x={L} y={H1 + GAP + 8} fontSize="12" style={{ fill: C.text }}>{tr.option} · premium{last ? `  (now ${f1(last[1])} · ${inr(tr.pnl)})` : ''}</text>
      <clipPath id={`up${uid}`}><rect x={L} y={T2 - 4} width={R - L} height={Math.max(0, y2(tr.entry_px) - T2 + 4)} /></clipPath>
      <clipPath id={`dn${uid}`}><rect x={L} y={y2(tr.entry_px)} width={R - L} height={Math.max(0, B2 - y2(tr.entry_px) + 4)} /></clipPath>
      {niceTicks(lo2, hi2, phone ? 3 : 4).map((v) => <g key={`b${v}`}><line x1={L} x2={R} y1={y2(v)} y2={y2(v)} style={{ stroke: 'var(--rowline)' }} />
        <text x={W - 4} y={y2(v) + 3.5} textAnchor="end" fontSize={fs} style={{ fill: C.mut }}>{f0(v)}</text></g>)}
      {area && <><polygon points={area} clipPath={`url(#up${uid})`} style={{ fill: C.ok, fillOpacity: 0.16 }} />
        <polygon points={area} clipPath={`url(#dn${uid})`} style={{ fill: C.bad, fillOpacity: 0.16 }} /></>}
      <line x1={x(tr.signal_e)} x2={RD} y1={y2(tr.entry_px)} y2={y2(tr.entry_px)} style={{ stroke: C.text }} strokeOpacity="0.7" strokeDasharray="2 3" />
      <text x={x(tr.signal_e) + 4} y={y2(tr.entry_px) - 4} fontSize={fs} style={{ fill: C.text }}>bought {f2(tr.entry_px)}</text>
      {top2.map(([v, col, label], i) => <g key={`p${i}`}>
        <line x1={x(tr.signal_e)} x2={RD} y1={y2(v)} y2={y2(v)} style={{ stroke: col }} strokeWidth={i === 2 ? 1.5 : 1} strokeDasharray={i === 2 ? null : '5 4'} />
        <text x={RD - 4} y={top2y[i]} textAnchor="end" fontSize={fs} style={{ fill: col }}>{label}</text></g>)}
      {line && <polyline points={line} fill="none" style={{ stroke: C.warn }} strokeWidth="2" strokeLinejoin="round" />}
      {last && <circle cx={x(last[0])} cy={y2(last[1])} r="4.5" style={{ fill: C.text, stroke: 'var(--panel)' }} strokeWidth="1.5" />}
    </g>}
    {xt.map((hm) => <text key={`t${hm}`} x={x(hm)} y={H - 6} fontSize={fs} textAnchor="middle" style={{ fill: C.mut }}>{short(hm)}</text>)}
    {nx && <text x={(NX0 + R) / 2} y={H - 6} fontSize={fs} textAnchor="middle" style={{ fill: C.mut }}>{nx.day_label.split(' ')[0]} 9:15 → 3:30</text>}
  </svg>;
}

// Outside market hours: the closed strip and the next trading day's range as a hatched band (CE above the high, PE below
// the low), with dotted arrows from the session's high / low when the range is the auto one saved at 3:20 PM
function NextBand({ nx, c, cs, x, nxX, y1, step, RD, NX0, R, T1, B1, fs, phone, uid }) {
  const wd = nx.day_label.split(' ')[0];
  const yh = y1(nx.high), yl = y1(nx.low);
  const hi = cs.length ? cs.reduce((a, k) => (k.h > a.h ? k : a)) : null, lo = cs.length ? cs.reduce((a, k) => (k.l < a.l ? k : a)) : null;
  const gap = Math.round((new Date(nx.day) - new Date(c.day)) / 864e5) - 1;
  const strip = phone ? 'closed' : gap >= 2 ? 'closed' : gap === 1 ? 'holiday' : 'overnight';
  return <g>
    <pattern id={`hx${uid}`} width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="8" style={{ stroke: C.blue }} strokeOpacity="0.35" /></pattern>
    <rect x={RD + 2} y={T1} width={NX0 - RD - 4} height={B1 - T1} style={{ fill: 'var(--rowline)' }} fillOpacity="0.6" />
    {!phone && <text x={(RD + NX0) / 2} y={(T1 + B1) / 2} fontSize={fs - 1} textAnchor="middle" style={{ fill: C.mut }} transform={`rotate(-90 ${(RD + NX0) / 2} ${(T1 + B1) / 2})`}>{strip}</text>}
    <rect x={NX0} y={yh} width={R - NX0} height={Math.max(1, yl - yh)} style={{ fill: C.blue, fillOpacity: 0.1 }} />
    <rect x={NX0} y={yh} width={R - NX0} height={Math.max(1, yl - yh)} fill={`url(#hx${uid})`} />
    <line x1={NX0} x2={R} y1={yh} y2={yh} style={{ stroke: C.blue }} strokeWidth="2" />
    <line x1={NX0} x2={R} y1={yl} y2={yl} style={{ stroke: C.blue }} strokeWidth="2" />
    <text x={R - 4} y={yh - 5} textAnchor="end" fontSize={fs} fontWeight="600" style={{ fill: C.blue }}>{phone ? '' : `${wd} high `}{f0(nx.high)} · CE above</text>
    <text x={R - 4} y={yl + 13} textAnchor="end" fontSize={fs} fontWeight="600" style={{ fill: C.blue }}>{phone ? '' : `${wd} low `}{f0(nx.low)} · PE below</text>
    <text x={(NX0 + R) / 2} y={(yh + yl) / 2 - 4} textAnchor="middle" fontSize={fs + 0.5} style={{ fill: C.text }}>{phone ? nx.day_label : `${nx.day_label} range · ${f0(nx.high - nx.low)} pts`}</text>
    <text x={(NX0 + R) / 2} y={(yh + yl) / 2 + 11} textAnchor="middle" fontSize={fs - 0.5} style={{ fill: C.mut }}>{phone ? `${f0(nx.high - nx.low)} pts · ${nx.source === 'auto' ? 'auto' : 'edited'}` : nx.source_label}</text>
    {!phone && [[nx.watch_from, `watch from ${short(nx.watch_from)}`], [nx.last_entry, `last entry ${short(nx.last_entry)}`]].map(([hm, t]) => <g key={t}>
      <line x1={nxX(hm)} x2={nxX(hm)} y1={T1} y2={B1} style={{ stroke: C.mut }} strokeDasharray="2 3" />
      <text x={nxX(hm) + 3} y={yl - 6} fontSize={fs - 1} style={{ fill: C.mut }}>{t}</text></g>)}
    {nx.from_day && hi && lo && Math.abs(hi.h - nx.high) < 0.6 && Math.abs(lo.l - nx.low) < 0.6 && <>
      {[[hi, hi.h, yh, 1], [lo, lo.l, yl, -1]].map(([k, v, yy, up]) => <g key={`ar${up}`}>
        <path d={up > 0 ? `M${x(k.t) + step / 2 - 5},${y1(v) - 9} L${x(k.t) + step / 2 + 5},${y1(v) - 9} L${x(k.t) + step / 2},${y1(v) - 2} Z` : `M${x(k.t) + step / 2 - 5},${y1(v) + 9} L${x(k.t) + step / 2 + 5},${y1(v) + 9} L${x(k.t) + step / 2},${y1(v) + 2} Z`} style={{ fill: C.warn }} />
        <line x1={x(k.t) + step / 2 + 6} x2={NX0 - 3} y1={yy} y2={yy} style={{ stroke: C.warn }} strokeDasharray="2 3" /></g>)}
      {!phone && <text x={Math.min(x(hi.t) + 10, RD - 170)} y={yh - 16} fontSize={fs - 0.5} style={{ fill: C.warn }}>{ampm(nx.range_at)}: saved as {wd} range</text>}</>}
  </g>;
}

// The distance ladder (≥ 900 px): stop / entry / now / target of the open (else the last) entry, points away and how far
// along the way to the target NIFTY is
function Ladder({ c }) {
  const ts = c.trades || [];
  const t = ts.find((x) => x.state === 'open') || ts[ts.length - 1];
  if (!t) return <div className="nrc-lad muted small">distance ladder · after an entry</div>;
  const sg = t.side === 'CE' ? 1 : -1;
  const now = N(t.state === 'open' ? (c.now?.spot ?? t.last_spot) : t.nifty_out);
  const pts = [t.stop_lvl, t.nifty_in, t.target_lvl, now].filter((v) => N(v) != null);
  const lo = Math.min(...pts), hi = Math.max(...pts);
  const top = (v) => `${(sg > 0 ? (v - lo) : (hi - v)) / ((hi - lo) || 1) * 100}%`;   // the stop on top, the target at the bottom
  const pct = now == null ? null : Math.round((now - t.nifty_in) * sg / t.target_pts * 100);
  const away = (v) => (now == null ? '' : `${f0(Math.abs(v - now))} pts away`);
  const fillA = Math.min(+top(t.nifty_in).slice(0, -1), now == null ? 0 : +top(now).slice(0, -1));
  const fillB = Math.max(+top(t.nifty_in).slice(0, -1), now == null ? 0 : +top(now).slice(0, -1));
  return <div className="nrc-lad">
    <div className="muted small">distance ladder{t.state === 'open' ? '' : ' · closed'}</div>
    <div className="nrc-ladb">
      <div className="nrc-rail"><i style={{ top: `${fillA}%`, height: `${fillB - fillA}%`, background: pct != null && pct < 0 ? 'var(--bad)' : 'var(--ok)' }} /></div>
      {[[t.stop_lvl, 'bad', `stop ${f0(t.stop_lvl)}`, away(t.stop_lvl)], [t.nifty_in, 'warn', `entry ${f0(t.nifty_in)}`, ''],
        ...(now != null ? [[now, 'text', `${t.state === 'open' ? 'now' : 'exit'} ${f0(now)}`, '']] : []), [t.target_lvl, 'ok', `target ${f0(t.target_lvl)}`, away(t.target_lvl)]]
        .map(([v, k, a, b]) => <div key={a} className={`nrc-pt ${k}`} style={{ top: top(v) }}><b /><span>{a}{b ? <em> {b}</em> : null}</span></div>)}
      {pct != null && <div className={`nrc-pct ${pct >= 0 ? 'up' : 'down'}`} style={{ top: `${(+top(now).slice(0, -1) + +top(pct >= 0 ? t.target_lvl : t.stop_lvl).slice(0, -1)) / 2}%` }}>{pct >= 0 ? `${pct}% of the way to target` : `${-pct}% toward the stop`}</div>}
    </div>
  </div>;
}
