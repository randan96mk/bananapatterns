import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import { cssVar, useTheme } from '../theme';
import { useIsPhone } from '../useMedia';
import { clock } from '../timefmt';
import { Head, Chip, Switch, Seg } from './ui2';

// ₿ BTC · 1-min trend-pullback scalper (PAPER: nothing reaches Delta's private API). Reads GET /api/crypto/scalp (stream
// topic "crypto_scalp", a 10 s re-read when the stream is quiet) and GET /api/crypto/scalp/candles; the switches and the
// settings save through PUT /api/crypto/scalp/settings; "Close now…" is POST /api/crypto/scalp/flat. Every number shown
// comes from the server (the page only adds and formats); every key is optional (an older server renders an empty page).

let LW = null;
const loadLW = () => import('lightweight-charts').then((m) => { LW = m; return m; });
const IST_OFF = 19800;                                   // the chart's times are unix + the IST offset (the axis reads IST)

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-US'));
const sg = (v, dp = 0) => (N(v) == null ? '—' : `${+v > 0 ? '+' : +v < 0 ? '−' : ''}${Math.abs(+v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })}`);
const neg = (v) => (N(v) == null ? '—' : +v === 0 ? '0' : `−${Math.abs(+v).toLocaleString('en-US', { maximumFractionDigits: 0 })}`);   // fees: always a cost
const x1 = (v) => (N(v) == null ? '—' : (+v).toFixed(1));
const tone = (v) => (N(v) == null ? 'muted' : +v > 0 ? 'up' : +v < 0 ? 'down' : 'muted');
const toUnix = (v) => {
  if (v == null || v === '') return null;
  if (typeof v === 'number') return v > 1e12 ? v / 1000 : v;
  const s = String(v);
  if (/^\d+(\.\d+)?$/.test(s)) return toUnix(+s);
  const ms = Date.parse(/[zZ]$|[+-]\d\d:?\d\d$/.test(s) ? s : `${s.replace(' ', 'T')}+05:30`);
  return Number.isNaN(ms) ? null : ms / 1000;
};
const clockOf = (v, sec = true) => { const u = toUnix(v); return u == null ? '' : clock(new Date(u * 1000).toISOString(), sec); };
const LAB = { t_signal: ['t_signal_label', 'time_label'], entry_at: ['entry_at_label', 'entry_label', 'time_label'], a_exit_at: ['a_exit_at_label', 'a_exit_label'],
  b_exit_at: ['b_exit_at_label', 'b_exit_label'], be_moved_at: ['be_moved_at_label', 'be_label'], closed_at: ['closed_at_label', 'closed_label'] };
const lab = (r, k, sec = true) => (LAB[k] || [`${k}_label`]).map((x) => r?.[x]).find(Boolean) || clockOf(r?.[k], sec) || '—';
const mmss = (s) => (s == null || s < 0 ? '—' : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`);
const json = (v) => { if (v && typeof v === 'object') return v; try { return v ? JSON.parse(v) : {}; } catch { return {}; } };
const isShort = (r) => /^s/i.test(String(r?.side || ''));
const sideWord = (r) => (isShort(r) ? 'SHORT' : 'LONG');
const phaseOf = (r) => { const p = String(r?.phase ?? '').toLowerCase(); return /closed|done|flat/.test(p) ? 0 : /2|runner/.test(p) ? 2 : 1; };
const stateOf = (r) => (['open', 'win', 'loss', 'flat'].includes(r?.state) ? r.state : !r?.closed_at && phaseOf(r) !== 0 ? 'open' : r?.is_loss ? 'loss' : 'win');
const slOf = (r) => r?.sl_orig ?? r?.sl;
const modeOf = (m) => (String(m || 'paper').toLowerCase() === 'real' ? 'real' : 'paper');
const Mode = ({ m }) => <span className={`scx-mode ${modeOf(m)}`}>{modeOf(m).toUpperCase()}</span>;

// the reason words (the server sends words; a code is turned into the same words)
const REASON = { target: 'target', stop: 'stop', sl: 'stop', be: 'breakeven', breakeven: 'breakeven', time: 'time stop', time_stop: 'time stop',
  trail: 'trail stop', trail_stop: 'trail stop', ema9: 'EMA9 break', ema9_break: 'EMA9 break', trend_break: 'EMA9 break', runner_max: 'runner max',
  max_time: 'runner max', session_end: 'session end', session: 'session end', owner: 'owner' };
function reasonWord(r, lot, P) {
  if (r?.[`${lot}_reason_word`]) return r[`${lot}_reason_word`];
  const raw = r?.[`${lot}_reason_label`] || r?.[`${lot}_reason`];
  if (!raw) return '';
  const w = REASON[String(raw).toLowerCase().replace(/[\s-]+/g, '_')] || String(raw);
  if (w === 'time stop' && P.scalp_time_stop_min != null) return `time stop ${P.scalp_time_stop_min}m`;
  if (w === 'runner max' && P.scalp_runner_max_min != null) return `runner max ${P.scalp_runner_max_min}m`;
  return w;
}

// every scalper setting (crypto.*), its words, its unit and its default
const SETS = [
  ['scalp_rr', 'reward : risk (target)', 'R', 1.5], ['scalp_be_r', 'move SL to breakeven at', 'R', 0.8], ['scalp_time_stop_min', 'time stop (phase 1)', 'm', 6],
  ['scalp_floor_r', 'runner floor', 'R', 0.5], ['scalp_trail_atr', 'runner trail', '×ATR', 1.0], ['scalp_runner_max_min', 'runner max (from entry)', 'm', 20],
  ['scalp_sl_min', 'SL distance · min', 'pts', 30], ['scalp_sl_max', 'SL distance · max', 'pts', 150], ['scalp_session_min', 'session length', 'm', 60],
  ['scalp_max_signals', 'max signals / session', '', 10], ['scalp_max_losses', 'max losses / session', '', 4], ['scalp_cooldown_s', 'cooldown after a signal closes', 's', 60],
  ['scalp_no_entry_last_min', 'no entry in the last', 'm', 4], ['scalp_fee_pct', 'fees (taker, per side)', '%', 0.05],
  ['scalp_filter_min_target', 'filter · min target (0 = off)', 'pts', 0], ['scalp_filter_extension', 'filter · extension (new 30-min low / high)', 'bool', false],
  ['scalp_telegram', 'Telegram lines (entry · exits · session end)', 'bool', true],
  ['scalp_alerts', 'Telegram level', 'alerts', 'all'],
];
// the Telegram level (crypto.scalp_alerts); switched on / off, max losing signals and a stale feed are sent at every level
const ALERTS = [['all', 'every event', 'entry, breakeven move, each lot exit and the session end'],
  ['signal', 'per signal', 'one message when a signal is fully closed (entry, Lot A, Lot B, result) + the session end'],
  ['session', 'per session', 'only the session end summary, one line per signal']];
const DEFAULTS = Object.fromEntries(SETS.map(([k, , , d]) => [k, d]));
const paramsOf = (d) => { const p = d?.params || {}; const o = { ...DEFAULTS }; SETS.forEach(([k]) => { const v = p[k] ?? p[k.replace(/^scalp_/, '')]; if (v != null) o[k] = v; }); return o; };

function palette() {
  return { bg: cssVar('--panel'), text: cssVar('--text'), grid: cssVar('--grid'), border: cssVar('--border'), up: cssVar('--ok') || '#1f9d61',
    down: cssVar('--bad') || '#d64545', muted: cssVar('--muted') || '#9aa3ad' };
}
const C = { ema9: '#2962ff', ema21: '#8250df', vwap: '#e08a2e', sl: '#d64545', be: '#8a939e', target: '#1f9d61', trail: '#0e9f9a', ses: '#5b6cff' };
const tickFmt = (time) => { const d = new Date(time * 1000); return `${d.getUTCHours() % 12 || 12}:${String(d.getUTCMinutes()).padStart(2, '0')}`; };
const fullFmt = (time) => { const d = new Date(time * 1000); const h = d.getUTCHours(); return `${h % 12 || 12}:${String(d.getUTCMinutes()).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };

// The session band under the candles (from the session start to its end or the right edge), labelled.
class BandPrim {
  constructor() { this.b = null; this.chart = null; this.req = null; const me = this; this.v = { zOrder: () => 'bottom', renderer: () => ({ draw: (t) => me.draw(t) }) }; }
  attached({ chart, requestUpdate }) { this.chart = chart; this.req = requestUpdate; }
  detached() { this.chart = null; this.req = null; }
  set(b) { this.b = b; if (this.req) this.req(); }
  updateAllViews() {}
  paneViews() { return [this.v]; }
  draw(target) {
    const b = this.b;
    if (!b || !this.chart) return;
    const ts = this.chart.timeScale();
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const half = (ts.options().barSpacing || 6) / 2;
      let x0 = ts.timeToCoordinate(b.t0);
      if (x0 == null) { const r = ts.getVisibleRange?.(); x0 = r && b.t0 < r.from ? 0 : null; } else x0 -= half;
      if (x0 == null) return;
      const x1e = b.t1 != null ? ts.timeToCoordinate(b.t1) : null;
      const x1 = x1e != null ? x1e + half : mediaSize.width;
      ctx.fillStyle = 'rgba(91,108,255,0.06)'; ctx.fillRect(x0, 0, Math.max(0, x1 - x0), mediaSize.height);
      ctx.strokeStyle = 'rgba(91,108,255,0.5)'; ctx.setLineDash([2, 3]); ctx.beginPath(); ctx.moveTo(x0 + 0.5, 0); ctx.lineTo(x0 + 0.5, mediaSize.height); ctx.stroke(); ctx.setLineDash([]);
      if (b.label) { ctx.font = '10.5px Inter, system-ui, sans-serif'; ctx.fillStyle = C.ses; ctx.textAlign = 'left'; ctx.fillText(b.label, Math.max(x0 + 5, 5), mediaSize.height - 8); }
    });
  }
}

// candles / lines in any of the shapes a server may send; times end up on the IST chart grid
const cT = (k) => k?.time ?? k?.t ?? (Array.isArray(k) ? k[0] : null);
function chartData(raw) {
  if (!raw || !Array.isArray(raw.candles)) return null;
  const cs = raw.candles.map((k) => (Array.isArray(k) ? { time: toUnix(k[0]), open: +k[1], high: +k[2], low: +k[3], close: +k[4] }
    : { time: toUnix(cT(k)), open: +(k.open ?? k.o), high: +(k.high ?? k.h), low: +(k.low ?? k.l), close: +(k.close ?? k.c) }))
    .filter((k) => k.time != null && Number.isFinite(k.close)).sort((a, b) => a.time - b.time);
  // unix or already on the chart grid (unix + IST)? whichever puts the last candle nearer now + IST
  const now = Date.now() / 1000;
  const last = cs.length ? cs[cs.length - 1].time : now;
  const shift = Math.abs(last + IST_OFF - (now + IST_OFF)) <= Math.abs(last - (now + IST_OFF)) ? IST_OFF : 0;
  const grid = (t) => { const u = toUnix(t); return u == null ? null : Math.floor((u + shift) / 60) * 60; };
  const gridU = (t) => { const u = toUnix(t); return u == null ? null : Math.floor((u + IST_OFF) / 60) * 60; };
  const candles = []; cs.forEach((k) => { const t = grid(k.time); if (candles.length && candles[candles.length - 1].time === t) candles[candles.length - 1] = { ...k, time: t }; else candles.push({ ...k, time: t }); });
  const line = (arr) => {
    if (!Array.isArray(arr)) return [];
    const out = arr.map((p, i) => (p != null && typeof p === 'object' ? { time: grid(Array.isArray(p) ? p[0] : cT(p)), value: N(Array.isArray(p) ? p[1] : p.value ?? p.v) }
      : { time: candles[i]?.time ?? null, value: N(p) })).filter((p) => p.time != null && p.value != null);
    const m = new Map(); out.forEach((p) => m.set(p.time, p)); return [...m.values()].sort((a, b) => a.time - b.time);
  };
  // marks: points {kind, time | t, price | px}, segments {kind, from, to, price}, the trail {kind: 'trail', points: [{time, value}]}
  const marks = [];
  (Array.isArray(raw.marks) ? raw.marks : []).forEach((m) => {
    const kind = String(m.kind || m.type || '').toLowerCase();
    if (Array.isArray(m.points)) { m.points.forEach((q) => { const t = grid(Array.isArray(q) ? q[0] : cT(q)); const v = N(Array.isArray(q) ? q[1] : q.value ?? q.price ?? q.px); if (t != null && v != null) marks.push({ kind, time: t, px: v }); }); return; }
    const t = grid(m.t ?? m.time ?? m.from), e = m.t_end ?? m.t1 ?? m.to;
    if (t != null) marks.push({ ...m, kind, time: t, end: e != null ? grid(e) : null, px: N(m.px ?? m.price ?? m.value) });
  });
  return { candles, ema9: line(raw.ema9), ema21: line(raw.ema21), vwap: line(raw.vwap), marks, grid: gridU };
}

// The 1-minute chart: candles, EMA9 / EMA21 / VWAP, the session band, the signal's entry marker, dashed SL / BE / target,
// the stepped runner trail and the exit markers (from the server's marks; else from the signal's own row).
function ScalpChart({ raw, sig, session, phone, viewKey }) {
  const box = useRef(null);
  const h = useRef(null);
  const theme = useTheme();
  const [lw, setLw] = useState(LW);
  useEffect(() => { if (!lw) loadLW().then(setLw).catch(() => {}); }, [lw]);
  const data = useMemo(() => chartData(raw), [raw]);
  useEffect(() => {
    if (!lw || !box.current) return undefined;
    const { createChart, createSeriesMarkers, CandlestickSeries, LineSeries } = lw;
    const pal = palette();
    const chart = createChart(box.current, {
      autoSize: true, layout: { background: { color: pal.bg }, textColor: pal.text, fontSize: 11 },
      grid: { vertLines: { color: pal.grid }, horzLines: { color: pal.grid } },
      timeScale: { borderColor: pal.border, timeVisible: true, secondsVisible: false, tickMarkFormatter: tickFmt, rightOffset: 3 },
      rightPriceScale: { borderColor: pal.border }, localization: { timeFormatter: fullFmt },
    });
    const candles = chart.addSeries(CandlestickSeries, { upColor: pal.up, downColor: pal.down, borderVisible: false, wickUpColor: pal.up, wickDownColor: pal.down,
      priceFormat: { type: 'price', precision: 0, minMove: 1 } });
    const ln = (color, w = 1.5) => chart.addSeries(LineSeries, { color, lineWidth: w, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const band = new BandPrim();
    candles.attachPrimitive(band);
    h.current = { chart, candles, ema9: ln(C.ema9), ema21: ln(C.ema21), vwap: ln(C.vwap), markers: createSeriesMarkers(candles, []), band, lvs: [], lw, pal };
    return () => { h.current = null; chart.remove(); };
  }, [lw, theme]);

  useEffect(() => {
    const c = h.current;
    if (!c || !data) return;
    let keep = null;
    if (c.viewKey === viewKey) { try { keep = c.chart.timeScale().getVisibleLogicalRange(); } catch { keep = null; } }
    c.candles.setData(data.candles);
    c.ema9.setData(data.ema9); c.ema21.setData(data.ema21); c.vwap.setData(data.vwap);
    c.lvs.forEach((x) => { try { c.chart.removeSeries(x); } catch { /* gone with the chart */ } });
    c.lvs = [];
    const { LineSeries, LineStyle, LineType } = c.lw;
    const times = data.candles.map((k) => k.time);
    const t0 = times[0], tN = times[times.length - 1];
    const clamp = (t) => (t == null ? null : Math.min(Math.max(t, t0), tN));
    const seg = (px, a, b, color, title, style = LineStyle.Dashed, w = 1) => {
      if (px == null || a == null || !times.length) return;
      const x0 = clamp(a), x1 = clamp(b ?? tN);
      if (x1 < x0) return;
      const s = c.chart.addSeries(LineSeries, { color, lineWidth: w, lineStyle: style, priceFormat: { type: 'price', precision: 0, minMove: 1 }, priceLineVisible: false, lastValueVisible: !!title, title: title || '',
        crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
      s.setData(x1 === x0 ? [{ time: x0, value: px }] : [{ time: x0, value: px }, { time: x1, value: px }]);
      c.lvs.push(s);
    };
    const M = data.marks;
    const find = (re) => M.filter((m) => re.test(m.kind));
    const mk = [];
    if (sig) {   // the signal's levels: the server's marks first, the row's own fields otherwise
      const g = data.grid;
      const tEnt = g(sig.entry_at ?? sig.t_signal), tBe = g(sig.be_moved_at), tEnd = sig.closed_at ? g(sig.closed_at) : null;
      const tA = g(sig.a_exit_at), tB = g(sig.b_exit_at);
      const lvl = (re, dflt) => { const xs = find(re); return xs.length ? xs.map((m) => [m.px, m.time, m.end]) : dflt; };
      lvl(/^(sl|stop)$/, [[N(slOf(sig)), tEnt, tBe ?? tA ?? tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.sl, phone ? 'SL' : 'SL'));
      lvl(/^(be|breakeven)$/, tBe ? [[N(sig.entry_level), tBe, tEnd]] : []).forEach(([p, a, b]) => seg(p, a, b, C.be, 'BE'));
      lvl(/^(target|tp)$/, [[N(sig.target), tEnt, tA ?? tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.target, 'T'));
      find(/^floor$/).forEach((m) => seg(m.px, m.time, m.end, C.trail, '', LineStyle.Dotted));
      // the runner trail: a stepped line through the server's trail points (solid; it only ever tightens)
      const tr = new Map(); find(/^(trail|runner|runner_sl)$/).forEach((m) => { if (m.px != null) tr.set(m.time, m.px); });
      if (!tr.size && N(sig.runner_sl) != null && tA) tr.set(tA, +sig.runner_sl);
      if (tr.size) {
        const pts = [...tr.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time: clamp(time), value }));
        const endT = tB ?? tEnd ?? tN;
        if (pts.length && clamp(endT) > pts[pts.length - 1].time) pts.push({ time: clamp(endT), value: pts[pts.length - 1].value });
        const uniq = []; pts.forEach((p) => { if (uniq.length && uniq[uniq.length - 1].time === p.time) uniq[uniq.length - 1] = p; else uniq.push(p); });
        const s = c.chart.addSeries(LineSeries, { color: C.trail, lineWidth: 2, priceFormat: { type: 'price', precision: 0, minMove: 1 }, lineType: LineType?.WithSteps ?? 1, priceLineVisible: false, lastValueVisible: true,
          title: phone ? 'trail' : 'runner SL', crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
        s.setData(uniq); c.lvs.push(s);
      }
      const short = isShort(sig);
      const ent = find(/^entry$/)[0];
      const te = ent?.time ?? tEnt;
      if (te != null && te >= t0 && te <= tN) mk.push({ time: te, position: short ? 'aboveBar' : 'belowBar', shape: short ? 'arrowDown' : 'arrowUp', color: short ? c.pal.down : c.pal.up,
        text: phone ? `#${sig.id ?? ''}` : `${sideWord(sig)} #${sig.id ?? ''} · ${f0(ent?.px ?? sig.entry_level)}` });
      const exits = find(/^(exit|exit_a|exit_b|a_exit|b_exit)$/);
      const ex = exits.length ? exits.map((m) => { const lot = String(m.lot || (/b/.test(m.kind.replace('exit', '')) ? 'b' : 'a')).toLowerCase();
        return { t: m.time, pts: N(m.pts ?? sig[`${lot}_pts`]), text: m.text || m.label || '' }; })
        : [[tA, sig.a_pts, 'Lot A'], [tB, sig.b_pts, 'Lot B']].filter(([t]) => t != null).map(([t, p, w]) => ({ t, pts: N(p), text: `${w} ${sg(p)}` }));
      ex.forEach((e) => { if (e.t >= t0 && e.t <= tN) mk.push({ time: e.t, position: (short ? e.pts >= 0 : e.pts < 0) ? 'belowBar' : 'aboveBar', shape: 'circle',
        color: e.pts == null ? c.pal.muted : e.pts >= 0 ? c.pal.up : c.pal.down, text: phone ? '' : e.text }); });
    }
    c.markers.setMarkers(mk.sort((a, b) => a.time - b.time));
    // the session band
    const sT0 = data.grid(session?.started), sT1 = data.grid(session?.ends);
    c.band.set(sT0 != null ? { t0: sT0, t1: sT1 != null && sT1 <= tN ? sT1 : null, label: `session ${session.number ?? session.id ?? ''} · ${session.started_label || clockOf(session.started, false)}–${session.ends_label || clockOf(session.ends, false)}${!phone && session.minutes_left != null ? ` · ${session.minutes_left} min left` : ''}` } : null);
    if (keep) { try { c.chart.timeScale().setVisibleLogicalRange(keep); } catch { /* ignore */ } }
    else if (times.length) { const n = times.length; try { c.chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - (phone ? 45 : 70)), to: n + 3 }); } catch { /* ignore */ } }
    c.viewKey = viewKey;
  }, [data, sig, session, lw, theme, phone, viewKey]);

  const k = data?.candles?.[data.candles.length - 1];
  const lastOf = (a) => (a?.length ? a[a.length - 1].value : null);
  return <div className="scx-chart" ref={box}>
    {k && <div className="scx-ohlc"><span>{phone ? '1m · ' : 'BTCUSD · Delta · 1m · '}O {f0(k.open)} H {f0(k.high)} L {f0(k.low)} C {f0(k.close)}</span>
      <span><i style={{ color: C.ema9 }}>EMA9 {f0(lastOf(data.ema9))}</i> <i style={{ color: C.ema21 }}>EMA21 {f0(lastOf(data.ema21))}</i> <i style={{ color: C.vwap }}>VWAP {f0(lastOf(data.vwap))}</i></span></div>}
    {(!data || !data.candles.length) && <div className="scx-empty muted small">{raw === undefined ? 'Loading the 1-minute candles…' : 'No 1-minute candles stored yet: they arrive while the feed runs.'}</div>}
  </div>;
}

// ── the session strip ──
function Strip({ d, P, save, busy, phone }) {
  const S = d?.session || null;
  const on = !!d?.on, trail = d?.trail !== false;
  const qty = N(d?.qty) ?? N(P.scalp_qty) ?? 2;
  const qa = trail ? Math.ceil(qty / 2) : qty, qb = trail ? qty - qa : 0;
  const askOn = (v) => {
    if (v && !window.confirm(`Turn the 1-min scalper ON?\n\nPAPER: every fill is simulated at the level, nothing is sent to Delta. A ${P.scalp_session_min}-minute session starts now and sessions run back to back, 24 h, until you switch it off.`)) return;
    save({ scalper: v });
  };
  const setQty = (q) => { const v = Math.max(1, Math.min(2000, Math.round(q))); if (v !== qty) save({ scalp_qty: v }); };
  return <div className="scx-strip">
    <span className="it"><Switch on={on} disabled={busy} onChange={askOn} title={on ? 'switch off: no new entries; an open signal still manages to its exit' : 'switch on: a session starts now'} />
      <b className={on ? 'up' : 'muted'}>strategy · {on ? 'ON' : 'OFF'}</b></span><span className="sep" />
    <span className="it"><Switch on={trail} disabled={busy} onChange={(v) => save({ scalp_trail: v })} title="on: Lot A takes the target, Lot B trails · off: the whole position exits like Lot A" />
      <span>runner trail · <b className={trail ? 'up' : 'muted'}>{trail ? 'ON' : 'OFF'}</b> <span className="muted">{trail ? '(50/50)' : '(all at target)'}</span></span></span><span className="sep" />
    <span className="it" title="Telegram level · switched on / off, max losing signals and a stale feed are sent at every level"><span className="k">alerts</span>
      <Seg small opts={ALERTS} v={P.scalp_alerts} set={(v) => { if (!busy && v !== P.scalp_alerts) save({ scalp_alerts: v }); }} /></span><span className="sep" />
    <span className="it"><span className="k">lots</span><span className="scx-lots">
      <button type="button" disabled={busy || qty <= 1} onClick={() => setQty(qty - 1)} aria-label="one lot less">−</button>
      <input className="box mono" type="number" min={1} max={2000} step={1} defaultValue={qty} key={qty} disabled={busy} aria-label="lots"
        title="contracts per signal · 1 to 2,000 (1,000 contracts = 1 BTC) · Enter or click away to save · applies from the next signal"
        onBlur={(e) => setQty(Number(e.target.value) || qty)} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }} />
      <button type="button" disabled={busy || qty >= 2000} onClick={() => setQty(qty + 1)} aria-label="one lot more">+</button>
      <span className="m">{trail ? `Lot A ${qa} · Lot B ${qb}` : `all ${qty} at target`}</span></span></span><span className="sep" />
    <span className="it">{S ? <><span className="k">session {S.number ?? S.id ?? ''}</span><span className="mono">{S.started_label || clockOf(S.started, false)}–{S.ends_label || clockOf(S.ends, false)}</span>
      {S.minutes_left != null && <span className="scx-chip b">{S.minutes_left} min left</span>}</> : <span className="muted">{on ? 'session starting…' : 'no session · one starts when switched on'}</span>}</span><span className="sep" />
    <span className="it mono">signals <b>{S?.signals ?? 0} / {S?.max_signals ?? P.scalp_max_signals}</b> · losses <b>{S?.losses ?? 0} / {S?.max_losses ?? P.scalp_max_losses}</b> · cooldown {N(S?.cooldown_left_s) ? <b className="warn">{S.cooldown_left_s} s</b> : <b className="muted">—</b>}</span>{!phone && <span className="sep" />}
    <span className="it mono">session <b className={tone(S?.points_level)}>{sg(S?.points_level)} pts</b> · fees <span className="down">{neg(S?.fees)}</span> · net <b className={tone(S?.net)}>{sg(S?.net)}</b></span>
    <span className="it end"><Mode m={d?.mode} /><span className="muted small">24 h · sessions back to back</span></span>
  </div>;
}

// ── the live signal ──
function LiveCard({ s, P, last, now, onFlat, busy }) {
  const short = isShort(s);
  const ph = phaseOf(s);
  const dist = N(s.dist);
  const ent = N(s.entry_level);
  const lp = N(s.ltp ?? s.last ?? last);
  const rNow = N(s.r_now) ?? (lp != null && ent != null && dist ? (short ? ent - lp : lp - ent) / dist : N(s.r));
  const el = (() => { const u = toUnix(s.entry_at ?? s.t_signal); return u == null ? null : Math.max(0, now - u); })();
  const lim = ph === 2 ? P.scalp_runner_max_min : P.scalp_time_stop_min;
  const beMoved = !!s.be_moved_at;
  const g = json(s.gate_json);
  const cd = g.candle || {};
  const cc = N(cd.c ?? cd.close ?? g.c);
  const ok = (b) => <span className={b ? 'up' : 'down'}>{b ? '✓' : '✗'}</span>;
  const lt = (a, b) => (short ? a < b : a > b);
  const beAt = ent != null && dist ? (short ? ent - P.scalp_be_r * dist : ent + P.scalp_be_r * dist) : null;
  return <div className={`scx-card ${short ? 'short' : 'long'}`}>
    <div className="hd"><span className="dot" /><span className="side">{sideWord(s)}</span><b className="mono">#{s.id ?? ''}</b><span className="mono">{lab(s, 'entry_at')}</span>
      <span>entry <b className="mono">{f0(ent)}</b> <span className="muted mono">(seen {f0(s.entry_seen)})</span></span><Mode m={s.mode} />
      <span className="r"><span className="scx-chip w">live · updates each tick</span>
        <button type="button" className="btn ghost small scx-flat" disabled={busy} onClick={onFlat} title="close the open lots now at the price seen (reason: owner)">Close now…</button></span></div>
    <div className="scx-tiles">
      <div className="tile"><div className="l">{beMoved ? 'SL → BE' : 'SL'}</div>
        <div className="v">{beMoved ? <><s className="muted">{f0(slOf(s))}</s> → {f0(ent)}</> : f0(slOf(s))}</div>
        <div className="s">{beMoved ? `moved at +${P.scalp_be_r}R · ${lab(s, 'be_moved_at', false)}` : `to BE at +${P.scalp_be_r}R (${f0(beAt)})`}</div>
        <div className="f">{beMoved ? `risk was ${f0(dist)} pts` : `risk ${f0(dist)} pts · 1R`}</div></div>
      <div className="tile"><div className="l">Target</div><div className="v up">{f0(s.target)}</div><div className="s">{P.scalp_rr}R · dist {f0(dist)}</div>
        <div className="f">{s.a_exit_at ? `hit ${lab(s, 'a_exit_at', false)}` : lp != null && N(s.target) != null ? `${f0(Math.abs(lp - s.target))} pts to go` : '—'}</div></div>
      <div className="tile"><div className="l">R now</div><div className={`v ${tone(rNow)}`}>{rNow == null ? '—' : sg(rNow, 1)}</div><div className="s">last {f0(lp)}</div>
        <div className="f">time {mmss(el)} / {lim}:00</div></div>
      <div className={`tile ${ph === 2 ? 'ph2' : ''}`}><div className="l">Phase</div><div className="v">{ph === 2 ? '2 · runner' : '1 · both lots'}</div>
        <div className="s">{ph === 2 ? <>Lot A closed <b className={tone(s.a_pts)}>{sg(s.a_pts)} pts</b></> : `A ${s.qty_a ?? '—'} · B ${s.qty_b ?? '—'} on one stop`}</div>
        <div className="f">{ph === 2 ? `@ ${reasonWord(s, 'a', P) || 'target'} · ${lab(s, 'a_exit_at', false)}` : 'target: A closes, B runs'}</div></div>
      <div className={`tile ${ph === 2 ? 'ph2' : ''}`}><div className="l">Lot B · {ph === 2 ? 'open' : 'with A'}</div>
        <div className="v">{ph === 2 ? `SL ${f0(s.runner_sl)}` : '—'}</div>
        <div className="s">{ph === 2 ? `trail ${x1(P.scalp_trail_atr)}×ATR${N(g.atr14) != null ? ` ${f0(g.atr14)}` : ''} · floor ${f0(s.runner_floor)}` : `runner after the target`}</div>
        <div className="f">{ph === 2 ? `best ${f0(s.runner_best)}` : `floor ${x1(P.scalp_floor_r)}R · trail ${x1(P.scalp_trail_atr)}×ATR`}</div></div>
      <div className="tile"><div className="l">Time</div><div className="v">{mmss(el)} <span className="muted sm">/ {lim}:00</span></div>
        <div className="s">{ph === 2 ? `runner max ${P.scalp_runner_max_min} m` : `time stop ${P.scalp_time_stop_min} m`}</div>
        <div className="f">{ph === 2 ? `time stop ${P.scalp_time_stop_min} m off (phase 2)` : `runner max ${P.scalp_runner_max_min} m from entry`}</div></div>
    </div>
    <div className="gate"><span className="k">gate at entry</span>
      {N(g.ema9) != null && <>{ok(lt(g.ema9, g.ema21))}<span className="mono">EMA9 {f0(g.ema9)} {short ? '<' : '>'} EMA21 {f0(g.ema21)}</span></>}
      {cc != null && N(g.vwap) != null && <>{ok(lt(cc, g.vwap))}<span className="mono">C {f0(cc)} {short ? '<' : '>'} VWAP {f0(g.vwap)}</span></>}
      {N(g.rsi7) != null && <>{ok(short ? g.rsi7 >= 25 && g.rsi7 <= 55 : g.rsi7 >= 45 && g.rsi7 <= 75)}<span className="mono">RSI7 {Math.round(g.rsi7)}</span></>}
      {g.trigger && <span className="scx-chip b">trigger {g.trigger} ({g.trigger === 'A' ? `EMA9 ${short ? 'rejection' : 'bounce'}` : `5-bar ${short ? 'breakdown' : 'breakout'}`})</span>}
      {!Object.keys(g).length && <span className="muted">—</span>}
    </div>
  </div>;
}

// ── the signals table (wide) and the stacked rows (phone) ──
const COLS = [['#', 40], ['Time', 98], ['Side', 62], ['Entry seen / level', 128, 1], ['SL', 66, 1], ['Target', 66, 1], ['Lot A exit · price · reason · pts', 0],
  ['Lot B exit · price · reason · pts', 0], ['Signal pts', 72, 1], ['Fixed-only (2×A)', 82, 1], ['Runner edge', 70, 1], ['Fees', 56, 1], ['Net', 64, 1], ['R', 54, 1], ['Mode', 64]];
function lotCell(r, lot, P) {
  const px_ = r[`${lot}_exit_level`], pts = r[`${lot}_pts`];
  if (px_ == null && pts == null) {
    if (lot === 'b' && stateOf(r) === 'open') return <><span className="run">running</span>{N(r.runner_sl) != null && <span className="rs"> · SL {f0(r.runner_sl)}</span>}</>;
    return <span className="muted">—</span>;
  }
  return <>{f0(px_)} <span className="rs">· {reasonWord(r, lot, P)} ·</span> <b className={tone(pts)}>{sg(pts)}</b></>;
}
const ptsOf = (r) => N(r.pts_total) ?? (N(r.a_pts) != null ? N(r.a_pts) + (N(r.b_pts) ?? 0) : null);
const netOf = (r) => N(r.net) ?? (ptsOf(r) != null && N(r.fees) != null ? ptsOf(r) - Math.abs(r.fees) : null);
const fixedOf = (r) => N(r.pts_fixed_only) ?? (N(r.a_pts) != null ? 2 * r.a_pts : null);
const edgeOf = (r) => N(r.runner_edge) ?? (N(r.b_pts) != null && N(r.a_pts) != null ? r.b_pts - r.a_pts : null);
const lotTitle = (r, lot, P) => (r[`${lot}_exit_seen`] != null ? `seen ${f0(r[`${lot}_exit_seen`])} · level ${f0(r[`${lot}_exit_level`])} · ${reasonWord(r, lot, P)} · ${lab(r, `${lot}_exit_at`)}` : undefined);

function groups(rows, d) {   // rows split by session (newest first), each past one under a divider
  const cur = d?.session?.id;
  const past = new Map((d?.sessions_past || []).map((s) => [s.id, s]));
  const out = []; let last;
  rows.forEach((r) => {
    const sid = r.session_id ?? cur;
    if (sid !== last && sid !== cur && sid != null) {
      const s = past.get(sid);
      out.push({ div: `session ${s?.number ?? sid}${s ? ` · ${s.started_label || clockOf(s.started, false)}–${s.ends_label || clockOf(s.ends, false)}` : ''} · closed` });
    }
    last = sid; out.push(r);
  });
  return out;
}
function totalsOf(rows, S) {
  const closed = rows.filter((r) => stateOf(r) !== 'open');
  const sum = (f) => closed.reduce((t, r) => t + (f(r) ?? 0), 0);
  return { n: rows.length, wins: closed.filter((r) => !r.is_loss).length, losses: closed.filter((r) => r.is_loss).length, open: rows.length - closed.length,
    pts: N(S?.points_level) ?? sum(ptsOf), fixed: sum(fixedOf), edge: sum(edgeOf), fees: N(S?.fees) ?? sum((r) => Math.abs(N(r.fees) ?? 0)),
    net: N(S?.net) ?? sum(netOf), r: sum((r) => N(r.r)) };
}

function SignalsTable({ rows, d, P, sel, onSel }) {
  const S = d?.session;
  const cur = rows.filter((r) => (r.session_id ?? S?.id) === S?.id);
  const T = totalsOf(cur, S);
  const open = cur.find((r) => stateOf(r) === 'open');
  return <table className="ftab scx-tab"><colgroup>{COLS.map(([h, w]) => <col key={h} style={w ? { width: w } : undefined} />)}</colgroup>
    <thead><tr>{COLS.map(([h, , n]) => <th key={h} className={n ? 'n' : ''} title={h}>{h}</th>)}</tr></thead>
    <tbody>{groups(rows, d).map((r, i) => (r.div ? <tr key={`d${i}`} className="grp"><td colSpan={COLS.length}>{r.div}</td></tr> : (() => {
      const st = stateOf(r), p = ptsOf(r), net = netOf(r);
      return <tr key={r.id ?? i} className={`r-${st} click ${sel === r.id ? 'sel' : ''}`} onClick={() => onSel(r.id)} title="show this signal on the chart">
        <td>{r.id}</td><td>{lab(r, 't_signal')}</td><td><b className={isShort(r) ? 'down' : 'up'}>{sideWord(r)}</b></td>
        <td className="n">{f0(r.entry_seen)} / <b>{f0(r.entry_level)}</b></td><td className="n">{f0(slOf(r))}</td><td className="n">{f0(r.target)}</td>
        <td className="ell" title={lotTitle(r, 'a', P)}>{lotCell(r, 'a', P)}</td><td className="ell" title={lotTitle(r, 'b', P)}>{lotCell(r, 'b', P)}</td>
        <td className="n"><b className={tone(p)}>{sg(p)}</b>{st === 'open' && <span className="run">*</span>}</td>
        <td className={`n ${tone(fixedOf(r))}`}>{sg(fixedOf(r))}</td><td className={`n ${tone(edgeOf(r))}`}>{sg(edgeOf(r))}</td>
        <td className="n down">{neg(r.fees)}</td><td className="n">{st === 'open' ? <span className="muted">—</span> : <b className={tone(net)}>{sg(net)}</b>}</td>
        <td className={`n ${st === 'open' ? 'run' : tone(r.r)}`}>{N(r.r) == null ? '—' : sg(r.r, 1)}</td><td><Mode m={r.mode} /></td></tr>;
    })()))}
    {cur.length > 0 && <tr className="tot"><td colSpan={8} className="ell" title={open ? '* realised only: the open signal is counted when it closes' : undefined}>
      session {S?.number ?? S?.id ?? ''} totals · {T.n} signals · {T.wins} wins · {T.losses} loss{T.losses === 1 ? '' : 'es'}{T.open ? ` · ${T.open} open` : ''}
      {open && <span className="rs"> (* realised only · #{open.id} counted when it closes)</span>}</td>
      <td className={`n ${tone(T.pts)}`}>{sg(T.pts)}</td><td className={`n ${tone(T.fixed)}`}>{sg(T.fixed)}</td><td className={`n ${tone(T.edge)}`}>{sg(T.edge)}</td>
      <td className="n down">{neg(T.fees)}</td><td className={`n ${tone(T.net)}`}>{sg(T.net)}</td><td className="n">{sg(T.r, 1)}</td><td /></tr>}
    </tbody></table>;
}

function SignalsStacked({ rows, d, P, sel, onSel }) {
  const S = d?.session;
  const cur = rows.filter((r) => (r.session_id ?? S?.id) === S?.id);
  const T = totalsOf(cur, S);
  return <div className="scx-stk">{groups(rows, d).map((r, i) => (r.div ? <div key={`d${i}`} className="dv">{r.div}</div> : (() => {
    const st = stateOf(r), p = ptsOf(r), net = netOf(r);
    const lot = (k) => (r[`${k}_pts`] == null ? (k === 'b' && st === 'open' ? <><span className="run">open</span>{N(r.runner_sl) != null && <> SL <b>{f0(r.runner_sl)}</b></>}</> : '—')
      : <>{reasonWord(r, k, P)} <b className={tone(r[`${k}_pts`])}>{sg(r[`${k}_pts`])}</b></>);
    return <div key={r.id ?? i} className={`sr r-${st} ${sel === r.id ? 'sel' : ''}`} onClick={() => onSel(r.id)}>
      <div className="a"><span>#{r.id} · <b className={isShort(r) ? 'down' : 'up'}>{sideWord(r)}</b> · <span className="mono">{lab(r, 't_signal')}</span></span>
        <span>{st === 'open' ? <span className="run">running</span> : <b className={`${tone(net)} mono`}>net {sg(net)}</b>}</span></div>
      <div className="b"><span>entry <b>{f0(r.entry_level)}</b> <span className="muted">({f0(r.entry_seen)})</span></span><span>SL <b>{f0(slOf(r))}</b> · T <b>{f0(r.target)}</b></span>
        <span>A · {lot('a')}</span><span>B · {lot('b')}</span>
        <span>pts <b className={tone(p)}>{sg(p)}</b> · fees <b className="down">{neg(r.fees)}</b></span><span>R <b>{N(r.r) == null ? '—' : sg(r.r, 1)}</b> · <Mode m={r.mode} /></span></div>
    </div>;
  })()))}
  {cur.length > 0 && <div className="sr tot"><span>session {S?.number ?? S?.id ?? ''} · {sg(T.pts)} pts · fees {neg(T.fees)} · <span className={tone(T.net)}>net {sg(T.net)}</span></span>
    <span>fixed-only {sg(T.fixed)} · runner edge {sg(T.edge)}</span></div>}</div>;
}

// ── past sessions ──
const sesLine = (s) => `s${s.number ?? s.id} ${s.started_label || clockOf(s.started, false)}–${s.ends_label || clockOf(s.ends, false)} · ${s.signals ?? 0} signals · net ${sg(s.net)}`;
function PastSessions({ list }) {
  const [open, setOpen] = useState(false);
  const [wk, setWk] = useState(null);
  useEffect(() => {
    if (!open) return undefined;
    let alive = true;
    api.scalpSessions(7).then((x) => { if (alive) setWk(Array.isArray(x) ? x : Array.isArray(x?.sessions) ? x.sessions : null); }).catch(() => { if (alive) setWk(null); });
    return () => { alive = false; };
  }, [open]);
  const rows = wk || list;
  return <div className="scx-fold">
    <button type="button" className="fh" onClick={() => setOpen(!open)} aria-expanded={open}><span>{open ? '▾' : '▸'}</span><b>Past sessions</b><span className="scx-chip">{list.length}</span>
      <span className="m">{list.length ? `last: ${list.slice(0, 2).map(sesLine).join(' · ')}` : 'none yet'}</span></button>
    {open && <div className="scx-dl"><span className="muted">download every signal with all its details (CSV):</span>
      {[[1, 'today + yesterday'], [7, '7 days'], [30, '30 days']].map(([n, l]) => <a key={n} className="btn ghost small" href={api.scalpExportUrl({ days: n })} download>{l}</a>)}</div>}
    {open && (rows.length ? <div className="scx-ps"><table className="ftab scx-wide">
      <thead><tr>{[['Session'], ['Date'], ['Signals', 1], ['Losses', 1], ['Pts', 1], ['Fees', 1], ['Net', 1], ['Ended'], ['CSV']].map(([h, n]) =>
        <th key={h} className={n ? 'n' : ''} title={`${h} · drag the corner to widen`}><div className="scx-rs">{h}</div></th>)}</tr></thead>
      <tbody>{rows.map((s, i) => <tr key={s.id ?? i}><td>s{s.number ?? s.id} · {s.started_label || clockOf(s.started, false)}–{s.ends_label || clockOf(s.ends, false)} <Mode m={s.mode} /></td>
        <td>{s.date_label || (toUnix(s.started) ? new Date(toUnix(s.started) * 1000).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short' }) : '—')}</td>
        <td className="n">{s.signals ?? 0}</td><td className="n">{s.losses ?? 0}</td><td className={`n ${tone(s.points_level)}`} title={String(s.points_level ?? '')}>{sg(s.points_level)}</td>
        <td className="n down" title={String(s.fees ?? '')}>{neg(s.fees)}</td><td className={`n ${tone(s.net)}`} title={String(s.net ?? '')}><b>{sg(s.net)}</b></td><td>{s.reason_end_label || s.reason_end || '—'}</td>
        <td>{s.id != null ? <a className="scx-csv" href={api.scalpExportUrl({ session: s.id })} download title="this session's signals with all their details">⤓ CSV</a> : '—'}</td></tr>)}</tbody></table></div>
      : <p className="muted small rempty">No closed sessions yet.</p>)}
  </div>;
}

// ── settings (every parameter; PUT /api/crypto/scalp/settings) ──
function Settings({ P, save, busy }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(null);
  const [msg, setMsg] = useState('');
  const cur = draft || P;
  const changed = SETS.map(([k]) => k).filter((k) => draft && String(draft[k]) !== String(P[k]));
  const set = (k, v) => setDraft({ ...(draft || P), [k]: v });
  const go = async () => {
    const bad = changed.filter((k) => typeof DEFAULTS[k] === 'number' && (cur[k] === '' || Number.isNaN(+cur[k])));
    if (bad.length) { setMsg(`not a number: ${bad.join(', ')}`); return; }
    const vals = Object.fromEntries(changed.map((k) => [k, typeof DEFAULTS[k] === 'boolean' ? !!cur[k] : typeof DEFAULTS[k] === 'string' ? cur[k] : +cur[k]]));
    const r = await save(vals);
    if (r.ok) { setDraft(null); setMsg('Saved · applies from the next signal'); } else setMsg(r.why);
  };
  return <div className="scx-fold">
    <button type="button" className="fh" onClick={() => setOpen(!open)} aria-expanded={open}><b>Settings {open ? '▾' : '▸'}</b>
      <span className="m">applies from the next signal · open trades keep the values they started with</span></button>
    {open && <><div className="scx-set">{SETS.map(([k, l, u]) => <div key={k} className={changed.includes(k) ? 'ch' : ''}><span className="k">{l}</span>
      {u === 'bool' ? <span className="v"><Switch on={!!cur[k]} onChange={(v) => set(k, v)} /> {cur[k] ? 'ON' : 'OFF'}</span>
        : u === 'alerts' ? <span className="v"><Seg small opts={ALERTS} v={cur[k]} set={(v) => set(k, v)} /></span>
        : <span className="v"><input className="btc-in" inputMode="decimal" value={String(cur[k] ?? '')} onChange={(e) => set(k, e.target.value)} aria-label={l} /><span className="u">{u}</span></span>}</div>)}</div>
    <div className="scx-save"><button type="button" className="btn small" disabled={busy || !changed.length} onClick={go}>Save{changed.length ? ` (${changed.length})` : ''}</button>
      <button type="button" className="btn ghost small" disabled={busy} onClick={() => { setDraft({ ...P, ...DEFAULTS }); setMsg('defaults filled · Save to keep'); }}>Reset to defaults</button>
      {draft && <button type="button" className="btn ghost small" onClick={() => { setDraft(null); setMsg(''); }}>Discard</button>}
      <span className={`small ${/^Saved|^defaults/.test(msg) ? 'muted' : 'down'}`}>{msg}</span></div></>}
  </div>;
}

const Legend = () => <div className="scx-leg">
  <span><i style={{ background: C.ema9 }} />EMA9</span><span><i style={{ background: C.ema21 }} />EMA21</span><span><i style={{ background: C.vwap }} />VWAP (rolling 120)</span>
  <span><i className="d" style={{ borderColor: C.sl }} />SL</span><span><i className="d" style={{ borderColor: C.be }} />BE</span><span><i className="d" style={{ borderColor: C.target }} />target</span>
  <span><i style={{ background: C.trail }} />runner trail (stepped · only tightens)</span><span>▼▲ entry · ● lot exit</span><span><i style={{ background: C.ses, opacity: 0.3, height: 8 }} />session</span>
  <span>mode <Mode m="paper" /> · <Mode m="real" /></span><span>row: <b className="run">amber</b> open · <b className="down">red</b> loss · <b className="up">green</b> closed</span>
  <span>exit reasons: target · stop · breakeven · time stop (phase 1, both lots) · trail stop · EMA9 break · runner max · session end · owner</span>
  <span>Telegram alerts: <b>every event</b> entry, breakeven, each lot exit, session end · <b>per signal</b> one message when a signal closes (entry, Lot A, Lot B, result) + the session end · <b>per session</b> the session end only, one line per signal · at every level: switched on / off, max losing signals, a feed stale &gt; 90 s</span></div>;

export default function ScalperPage({ tabs }) {
  const phone = useIsPhone();
  const [d, reload, loadErr] = useLiveOr('crypto_scalp', api.getScalp, 10000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const P = useMemo(() => paramsOf(d), [d]);
  const rows = useMemo(() => (Array.isArray(d?.signals) ? d.signals : []), [d]);
  const liveSig = d?.live && typeof d.live === 'object' ? d.live : null;
  const chosen = (sel != null && rows.find((r) => r.id === sel)) || liveSig || null;
  useEffect(() => { if (!liveSig) return undefined; const t = setInterval(() => setNow(Date.now() / 1000), 1000); return () => clearInterval(t); }, [liveSig]);
  // the 1-minute candles: re-read every 10 s, when the payload changes (throttled to 5 s) and on a new selection
  const [raw, setRaw] = useState(undefined);
  const lastGet = useRef(0);
  const selId = sel != null ? sel : null;
  useEffect(() => {
    let alive = true;
    const get = () => { lastGet.current = Date.now(); api.scalpCandles(180, selId ?? undefined).then((x) => { if (alive) setRaw(x); }).catch(() => { if (alive) setRaw((o) => (o === undefined ? null : o)); }); };
    get();
    const t = setInterval(get, 10000);
    return () => { alive = false; clearInterval(t); };
  }, [selId]);
  useEffect(() => {
    if (!d || Date.now() - lastGet.current < 5000) return;
    lastGet.current = Date.now();
    api.scalpCandles(180, selId ?? undefined).then(setRaw).catch(() => {});
  }, [d]); // eslint-disable-line react-hooks/exhaustive-deps
  const lastClose = useMemo(() => { const c = raw?.candles; const k = Array.isArray(c) && c.length ? c[c.length - 1] : null; return k ? N(k.close ?? k.c ?? (Array.isArray(k) ? k[4] : null)) : null; }, [raw]);
  const save = async (vals) => {
    setBusy(true);
    try { const r = await api.scalpSettings(vals); if (r && typeof r === 'object' && 'session' in r) push('crypto_scalp', r); reload(); setErr(''); return { ok: true }; }
    catch (e) { setErr(e.message); return { ok: false, why: e.message }; } finally { setBusy(false); }
  };
  const flat = async () => {
    if (!liveSig || !window.confirm(`Close #${liveSig.id ?? ''} now?\n\nEvery open lot closes at the price seen (reason: owner). PAPER: nothing is sent to Delta.`)) return;
    setBusy(true);
    try { const r = await api.scalpFlat(); if (r && typeof r === 'object' && 'session' in r) push('crypto_scalp', r); reload(); setErr(''); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  };
  // ⛶ full screen chart (a fixed overlay; Esc leaves)
  const [full, setFull] = useState(false);
  useEffect(() => {
    if (!full) return undefined;
    const k = (e) => { if (e.key === 'Escape') setFull(false); };
    window.addEventListener('keydown', k); document.body.classList.add('btc-full-open');
    return () => { window.removeEventListener('keydown', k); document.body.classList.remove('btc-full-open'); };
  }, [full]);
  const H = d?.health || {};
  const hState = H.state || (d ? (d.on ? 'running' : 'off') : '—');
  const missing = !d && loadErr;
  const S = d?.session;
  return <div className="rd scx">
    <Head title="₿ BTC" right={<><Chip dot={hState === 'running' ? 'ok' : hState === 'no data' ? 'warn' : undefined} c={hState === 'no data' ? 'warn' : ''}
      title={`candles ${H.candles_age_s ?? '—'} s old · ticker ${H.ticker_age_s ?? '—'} s old`}>{hState}{H.candles_age_s != null ? ` · candle ${H.candles_age_s} s` : ''}{H.ticker_age_s != null && !phone ? ` · tick ${H.ticker_age_s} s` : ''}</Chip>
      <Chip c="warn" title="paper: fills are simulated at the level; nothing reaches the broker">paper · no orders</Chip></>}>
      <span className="muted small">BTCUSD perpetual · Delta Exchange · IST</span></Head>
    {tabs}
    {missing && <div className="rbanner warn">The scalper is not on this server yet ({loadErr}). The page fills in when GET /api/crypto/scalp answers.</div>}
    {err && <div className="rbanner bad">{err}</div>}
    <Strip d={d} P={P} save={save} busy={busy || !d} phone={phone} />
    <h4 className="scx-h">live signal</h4>
    {liveSig ? <LiveCard s={liveSig} P={P} last={N(d?.ltp) ?? lastClose} now={now} onFlat={flat} busy={busy} />
      : <div className="scx-none muted">{d?.on ? <>No open signal · waiting for a closed 1-minute candle that passes the gate{N(S?.cooldown_left_s) ? ` · cooldown ${S.cooldown_left_s} s` : ''}</> : <>Strategy off · switch it on above to start a {P.scalp_session_min}-minute session</>}</div>}
    <h4 className="scx-h">chart · 1 min</h4>
    <div className={`rpanel scx-cp ${full ? 'scx-full' : ''}`}>
      <div className="ph"><b>BTCUSD · 1m</b><span className="r">{chosen && sel != null && <button type="button" className="btn ghost small" onClick={() => setSel(null)} title="back to the live signal">#{chosen.id} ✕</button>}
        <button type="button" className="btn ghost small" onClick={() => setFull(!full)}>{full ? '✕ Exit' : phone ? '⛶' : '⛶ Full screen'}</button></span></div>
      <div className="scx-tools"><span className="scx-chip">EMA9 · EMA21 · VWAP</span><span className="scx-chip b">trade levels · {chosen ? `#${chosen.id}` : 'none'}</span><span className="scx-chip">session shading · on</span></div>
      <ScalpChart raw={raw} sig={chosen} session={S} phone={phone} viewKey={`${sel ?? ''}|${full ? 'f' : ''}`} />
    </div>
    <h4 className="scx-h">signals · {S ? `session ${S.number ?? S.id ?? ''}, ` : ''}newest first</h4>
    <div className="rpanel scx-sp">{rows.length ? (phone ? <SignalsStacked rows={rows} d={d} P={P} sel={sel} onSel={(id) => setSel(id === sel ? null : id)} />
      : <SignalsTable rows={rows} d={d} P={P} sel={sel} onSel={(id) => setSel(id === sel ? null : id)} />)
      : <p className="muted small rempty">No signals in this session yet: each one appears here when it fires, with both lots, both prices and the fees.</p>}</div>
    <PastSessions list={Array.isArray(d?.sessions_past) ? d.sessions_past : []} />
    <Settings P={P} save={save} busy={busy || !d} />
    <Legend />
  </div>;
}
