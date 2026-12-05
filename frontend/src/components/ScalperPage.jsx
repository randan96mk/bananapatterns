import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import { cssVar, useTheme } from '../theme';
import { useIsPhone } from '../useMedia';
import { clock } from '../timefmt';
import { Head, Chip, Switch, Seg } from './ui2';

// ₿ BTC · scalper v2: two PAPER accounts (A, B) on the same live feed, each with its own timeframe, settings, book and
// trade numbers (nothing reaches Delta's private API). Reads GET /api/crypto/scalp2 (stream topic "crypto_scalp2", a 10 s
// re-read when the stream is quiet), /scalp2/candles (the account's timeframe), /scalp2/report and /scalp2/compare; the
// switches and the settings save through PUT /scalp2/account and PUT /scalp2/settings; "Close now…" is POST /scalp2/flat.
// Every number comes from the server (the page adds, divides and formats); every key is optional (an older server, or the
// routes missing: the page renders its empty states). Trigger A = EMA9 rejection (short) / bounce (long); trigger B =
// 5-bar breakdown (close < low of the 5 candles before) / breakout (close > high of the 5 before).

let LW = null;
const loadLW = () => import('lightweight-charts').then((m) => { LW = m; return m; });
const IST_OFF = 19800;
const TFS = ['1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '1d'];
const TF_S = { '1m': 60, '3m': 180, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '2h': 7200, '4h': 14400, '1d': 86400 };
const tfWord = (tf) => ({ '1m': '1 min', '3m': '3 min', '5m': '5 min', '15m': '15 min', '30m': '30 min', '1h': '1 hour', '2h': '2 hours', '4h': '4 hours', '1d': '1 day' }[tf] || tf || '—');

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { maximumFractionDigits: Math.abs(+v) < 100 && +v % 1 ? 1 : 0 }));
const fx = (v, dp = 2) => (N(v) == null ? '—' : (+v).toFixed(dp));
const sgn = (v) => (+v > 0 ? '+' : +v < 0 ? '−' : '');
const sR = (v, dp = 2) => (N(v) == null ? '—' : `${sgn(v)}${Math.abs(+v).toFixed(dp)}R`);
const sN = (v, dp = 2) => (N(v) == null ? '—' : `${sgn(v)}${Math.abs(+v).toFixed(dp)}`);
const inr = (v, sign = true) => (N(v) == null ? '—' : `${sign ? sgn(v) : +v < 0 ? '−' : ''}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
const usd = (v, sign = false) => (N(v) == null ? '—' : `${sign ? sgn(v) : +v < 0 ? '−' : ''}$${Math.abs(+v).toFixed(1)}`);
const pct = (v, dp = 2) => (N(v) == null ? '—' : `${(+v).toFixed(dp)} %`);
const tone = (v) => (N(v) == null ? 'muted' : +v > 0 ? 'up' : +v < 0 ? 'down' : 'muted');
const toUnix = (v) => {
  if (v == null || v === '') return null;
  if (typeof v === 'number') return v > 1e12 ? v / 1000 : v;
  const s = String(v);
  if (/^\d+(\.\d+)?$/.test(s)) return toUnix(+s);
  const ms = Date.parse(/[zZ]$|[+-]\d\d:?\d\d$/.test(s) ? s : `${s.replace(' ', 'T')}Z`);   // the scalper's times are UTC
  return Number.isNaN(ms) ? null : ms / 1000;
};
const isoOf = (v) => { const u = toUnix(v); return u == null ? null : new Date(u * 1000).toISOString(); };
const clk = (v) => { const i = isoOf(v); return i ? clock(i) : ''; };
const LAB = { signal_t: 'signal_label', order_at: 'order_label', entry_at: 'entry_label', be_at: 'be_label', partial_at: 'partial_label', exit_at: 'exit_label', t: 'time_label' };
const lab = (r, k) => r?.[LAB[k]] || r?.[`${k}_label`] || clk(r?.[k]) || '—';
const dayKey = (v) => { const u = toUnix(v); return u == null ? '' : new Date((u + IST_OFF) * 1000).toISOString().slice(0, 10); };
const dayWord = (v) => { const u = toUnix(v); return u == null ? '' : new Date(u * 1000).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' }); };
const json = (v) => { if (v && typeof v === 'object') return v; try { return v ? JSON.parse(v) : {}; } catch { return {}; } };
const isShort = (r) => /^s/i.test(String(r?.side || ''));
const sideWord = (r) => (isShort(r) ? 'SHORT' : 'LONG');
const durWord = (min) => (min == null ? '' : min >= 1440 && min % 1440 === 0 ? `${min / 1440} d` : min >= 60 ? `${+(min / 60).toFixed(1)} h` : `${min} min`);

// the trigger words (the server sends trigger_word; a bare letter becomes the same words)
const trigWord = (r) => r?.trigger_word || (String(r?.trigger || '').toUpperCase() === 'A' ? `A · EMA9 ${isShort(r) ? 'rejection' : 'bounce'}`
  : String(r?.trigger || '').toUpperCase() === 'B' ? `B · 5-bar ${isShort(r) ? 'breakdown' : 'breakout'}` : r?.trigger || '');
const trigLetter = (r) => String(r?.trigger || r?.trigger_word || '').trim().charAt(0).toUpperCase();
const Trig = ({ r, t }) => { const L = t || trigLetter(r); return L ? <span className={`s2-trg ${L}`} title={r ? trigWord(r) : undefined}>{L}</span> : null; };
const EXIT = { stop: 'stop', sl: 'stop', breakeven: 'breakeven', be: 'breakeven', partial: 'partial', target: 'target', runner_trail: 'runner trail', trail: 'runner trail',
  max_hold: 'max hold', owner: 'owner', day_end: 'day end', cancelled: 'cancelled' };
const exitWord = (r) => r?.exit_reason_word || EXIT[String(r?.exit_reason || '').toLowerCase()] || r?.exit_reason || '';
const SKIP = { min_r_pct: ['1R too small (cost)', 'small'], max_cost_r: ['cost too high', 'small'], daily_limit: ['daily limit', 'lim'], margin: ['margin', 'lim'],
  data_gap: ['data gap', 'gap'], max_trades: ['max trades / day', 'lim'], cooldown: ['cooldown', 'gap'], open: ['already open', 'gap'] };
const skipKind = (reason) => { const r = String(reason || '').toLowerCase(); return r.startsWith('gate') ? 'gate' : SKIP[r]?.[1] || 'gap'; };
const skipName = (reason) => { const r = String(reason || '').toLowerCase(); if (r.startsWith('gate:')) return `gate ${r.slice(5).toUpperCase().replace('RSI7', 'RSI7').replace(/_/g, ' ')}`; return SKIP[r]?.[0] || r.replace(/_/g, ' '); };
function skipText(s) {
  if (s?.text) return s.text;
  if (s?.reason_word) return s.reason_word;
  const r = String(s?.reason || '').toLowerCase();
  if (r === 'min_r_pct' || r === 'max_cost_r') return `1R ${pct(s.r_pct)} < min ${pct(s.min_r_pct)}${N(s.cost_r) != null ? ` · cost ${fx(s.cost_r)}R` : ''}`;
  if (r.startsWith('gate:')) { const g = json(s.gate_json); const k = r.slice(5); const v = g[k] ?? g[k.toLowerCase()]; return `${skipName(r)}${N(v) != null ? ` ${Math.round(v)}` : ''}`; }
  return skipName(r);
}

// every v2 setting: [key, words, kind, group]; kind: 'num' | 'bool' | 'tf' | [options]
const SETS = [
  ['timeframe', 'timeframe', 'tf', 'signal'], ['vwap_anchor', 'VWAP anchor', ['day', 'week', 'rolling120'], 'signal'],
  ['entry_order', 'entry order', ['limit', 'market'], 'entry & size'], ['limit_valid_bars', 'limit valid (bars)', 'num', 'entry & size'],
  ['sizing_mode', 'sizing', ['fixed_qty', 'risk'], 'entry & size'], ['qty', 'qty (contracts)', 'num', 'entry & size'],
  ['risk_per_trade_inr', 'risk per trade (₹, risk mode)', 'num', 'entry & size'], ['max_leverage', 'max leverage', 'num', 'entry & size'],
  ['allow_reverse', 'allow reverse', 'bool', 'entry & size'],
  ['stop_mode', 'stop mode', ['atr', 'today'], 'exits'], ['stop_atr_mult', 'stop × ATR14', 'num', 'exits'],
  ['stop_buffer_atr', 'today\'s rule · buffer × ATR', 'num', 'exits'], ['stop_clamp_min_atr', 'today\'s rule · min × ATR', 'num', 'exits'], ['stop_clamp_max_atr', 'today\'s rule · max × ATR', 'num', 'exits'],
  ['stop_buffer_pts', 'today\'s rule · buffer pts (blank = ATR)', 'num', 'exits'], ['stop_min_pts', 'today\'s rule · min pts (blank = ATR)', 'num', 'exits'], ['stop_max_pts', 'today\'s rule · max pts (blank = ATR)', 'num', 'exits'],
  ['stop_fill', 'stop fills at', ['worse', 'level'], 'exits'],
  ['lots_mode', 'lots mode', ['single_with_runner', 'two_lots'], 'exits'], ['partial_pct', 'partial %', 'num', 'exits'], ['target_r', 'partial target (R)', 'num', 'exits'],
  ['breakeven_trigger_r', 'breakeven trigger (R)', 'num', 'exits'], ['breakeven_offset_pct', 'breakeven offset % (blank = round trip)', 'num', 'exits'],
  ['runner_trail_atr', 'runner trail × ATR14', 'num', 'exits'], ['max_hold_bars', 'max hold (bars)', 'num', 'exits'],
  ['two_lots_time_stop_bars', 'two lots · time stop (bars)', 'num', 'exits'], ['two_lots_runner_max_bars', 'two lots · runner max (bars)', 'num', 'exits'],
  ['two_lots_floor_r', 'two lots · runner floor (R)', 'num', 'exits'], ['two_lots_trail_atr', 'two lots · trail × ATR', 'num', 'exits'],
  ['max_trades_per_day', 'max trades / day (UTC)', 'num', 'limits'], ['daily_loss_limit_r', 'daily loss limit (R)', 'num', 'limits'],
  ['cooldown_bars', 'cooldown (bars)', 'num', 'limits'], ['max_cost_r', 'max cost (R)', 'num', 'limits'], ['alerts', 'Telegram alerts', ['all', 'signal', 'day', 'off'], 'limits'],
  ['fee_maker_pct', 'maker fee %', 'num', 'costs'], ['fee_taker_pct', 'taker fee %', 'num', 'costs'], ['gst_on_fees_pct', 'GST on fees %', 'num', 'costs'],
  ['slippage_pct', 'slippage % (market / stop)', 'num', 'costs'], ['funding', 'funding (8-hourly)', 'bool', 'costs'], ['maintenance_pct', 'maintenance margin %', 'num', 'costs'],
  ['usd_inr', 'USD/INR', 'num', 'costs'], ['equity_inr', 'equity (paper, ₹)', 'num', 'costs'],
];
const GROUPS = ['signal', 'entry & size', 'exits', 'limits', 'costs'];
const OPT_WORD = { fixed_qty: 'fixed qty', single_with_runner: 'single + runner', two_lots: 'two lots', atr: 'ATR', today: "today's rule", rolling120: 'rolling 120',
  off: 'off', day: 'day', worse: 'worse of level / next trade', level: 'the level', limit: 'limit', market: 'market', week: 'week' };
const ALERT_WORD = { all: 'all (entry, exit, skip)', signal: 'per closed trade', day: 'day summary', off: 'off' };
const ALERTS = [['all', 'all', 'every entry, exit and skip'], ['signal', 'trades', 'one message per closed trade'], ['day', 'day', 'the day summary only'], ['off', 'off', 'none']];

// the effective settings and the cost numbers (the server's, else worked out from the fees)
function costOf(E, acct) {
  const mk = N(E.fee_maker_pct), tk = N(E.fee_taker_pct), g = N(E.gst_on_fees_pct) ?? 0, sl = N(E.slippage_pct) ?? 0;
  const ec = acct?.expected_cost_pct ?? E.expected_cost_pct;   // the server's {round_trip, min_r_pct, …} (or a bare %)
  const ecO = ec && typeof ec === 'object' ? ec : {};
  const rt = N(ecO.round_trip ?? ecO.total) ?? N(typeof ec === 'object' ? null : ec) ?? (mk != null && tk != null ? (mk + tk) * (1 + g / 100) + sl : null);
  const mc = N(E.max_cost_r);
  const minR = N(ecO.min_r_pct) ?? N(acct?.min_r_pct ?? E.min_r_pct) ?? (rt != null && mc ? rt / mc : null);
  const be = N(acct?.be_offset_pct) ?? N(E.breakeven_offset_pct) ?? rt;
  return { rt, minR, be, mc };
}

function palette() {
  return { bg: cssVar('--panel'), text: cssVar('--text'), grid: cssVar('--grid'), border: cssVar('--border'), up: cssVar('--ok') || '#1f9d61',
    down: cssVar('--bad') || '#d64545', muted: cssVar('--muted') || '#9aa3ad' };
}
const C = { ema9: '#2962ff', ema21: '#8250df', vwap: '#e08a2e', sl: '#d64545', be: '#8a939e', target: '#1f9d61', trail: '#0e9f9a', entry: '#2962ff', sig: '#e08a2e' };
const tickFmt = (time) => { const d = new Date(time * 1000); return `${d.getUTCHours() % 12 || 12}:${String(d.getUTCMinutes()).padStart(2, '0')}`; };
const fullFmt = (time) => { const d = new Date(time * 1000); const h = d.getUTCHours(); return `${d.getUTCDate()} ${['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getUTCMonth()]} ${h % 12 || 12}:${String(d.getUTCMinutes()).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };

// shaded spans behind the candles (one per trade: entry → exit or the right edge)
class SpanPrim {
  constructor() { this.sp = []; this.chart = null; this.req = null; const me = this; this.v = { zOrder: () => 'bottom', renderer: () => ({ draw: (t) => me.draw(t) }) }; }
  attached({ chart, requestUpdate }) { this.chart = chart; this.req = requestUpdate; }
  detached() { this.chart = null; this.req = null; }
  set(sp) { this.sp = sp || []; if (this.req) this.req(); }
  updateAllViews() {}
  paneViews() { return [this.v]; }
  draw(target) {
    if (!this.chart || !this.sp.length) return;
    const ts = this.chart.timeScale();
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      const half = (ts.options().barSpacing || 6) / 2;
      this.sp.forEach((s) => {
        const a = ts.timeToCoordinate(s.t0); if (a == null) return;
        const b = s.t1 != null ? ts.timeToCoordinate(s.t1) : null;
        const x0 = a - half, x1 = b != null ? b + half : mediaSize.width;
        ctx.fillStyle = s.color; ctx.fillRect(x0, 0, Math.max(0, x1 - x0), mediaSize.height);
      });
    });
  }
}

// candles / lines from the server (chart time = unix + IST, on the account's timeframe grid)
const cT = (k) => k?.time ?? k?.t ?? (Array.isArray(k) ? k[0] : null);
function chartData(raw, tfS) {
  if (!raw || !Array.isArray(raw.candles)) return null;
  const step = N(raw.tf_s) || TF_S[raw.tf] || tfS || 60;
  const cs = raw.candles.map((k) => (Array.isArray(k) ? { time: toUnix(k[0]), open: +k[1], high: +k[2], low: +k[3], close: +k[4] }
    : { time: toUnix(cT(k)), open: +(k.open ?? k.o), high: +(k.high ?? k.h), low: +(k.low ?? k.l), close: +(k.close ?? k.c) }))
    .filter((k) => k.time != null && Number.isFinite(k.close)).sort((a, b) => a.time - b.time);
  const now = Date.now() / 1000;
  const last = cs.length ? cs[cs.length - 1].time : now;
  const shift = raw.time === 'chart' || raw.offset != null ? 0 : raw.time === 'unix' ? IST_OFF : Math.abs(last - (now + IST_OFF)) <= Math.abs(last + IST_OFF - (now + IST_OFF)) ? 0 : IST_OFF;
  const grid = (t) => { const u = toUnix(t); return u == null ? null : Math.floor((u + shift) / step) * step; };
  const gridU = (t) => { const u = toUnix(t); return u == null ? null : Math.floor((u + IST_OFF) / step) * step; };   // ISO row times → the chart grid
  const candles = []; cs.forEach((k) => { const t = grid(k.time); if (candles.length && candles[candles.length - 1].time === t) candles[candles.length - 1] = { ...k, time: t }; else candles.push({ ...k, time: t }); });
  const line = (arr) => {
    if (!Array.isArray(arr)) return [];
    const out = arr.map((p, i) => (p != null && typeof p === 'object' ? { time: grid(Array.isArray(p) ? p[0] : cT(p)), value: N(Array.isArray(p) ? p[1] : p.value ?? p.v) }
      : { time: candles[i]?.time ?? null, value: N(p) })).filter((p) => p.time != null && p.value != null);
    const m = new Map(); out.forEach((p) => m.set(p.time, p)); return [...m.values()].sort((a, b) => a.time - b.time);
  };
  const flat = []; (Array.isArray(raw.marks) ? raw.marks : []).forEach((m) => { if (Array.isArray(m.points)) m.points.forEach((q) => flat.push({ kind: m.kind, id: m.id, time: q.time ?? q[0], price: q.value ?? q.price ?? q[1] })); else flat.push(m); });
  const marks = flat.map((m) => ({ ...m, kind: String(m.kind || m.type || '').toLowerCase(),
    time: grid(m.time ?? m.t ?? m.from), end: m.end ?? m.to ?? m.t_end, px: N(m.price ?? m.px ?? m.value) }))
    .map((m) => ({ ...m, end: m.end != null ? grid(m.end) : null })).filter((m) => m.time != null);
  return { candles, ema9: line(raw.ema9), ema21: line(raw.ema21), vwap: line(raw.vwap), marks, grid: gridU, atr: N(raw.atr14 ?? raw.atr), tradeId: raw.trade_id };
}

// The chart of the account's timeframe: candles, EMA9 / EMA21 / VWAP, the shaded trades, the selected (else live) trade's
// levels (limit, SL, partial, BE trigger, BE stop, runner trail) and the markers (signal ●, entry ▲▼, exit ✕).
function ScalpChart({ raw, tf, trades, sig, E, phone, viewKey }) {
  const box = useRef(null);
  const h = useRef(null);
  const theme = useTheme();
  const [lw, setLw] = useState(LW);
  useEffect(() => { if (!lw) loadLW().then(setLw).catch(() => {}); }, [lw]);
  const data = useMemo(() => chartData(raw, TF_S[tf]), [raw, tf]);
  useEffect(() => {
    if (!lw || !box.current) return undefined;
    const { createChart, createSeriesMarkers, CandlestickSeries, LineSeries } = lw;
    const pal = palette();
    const chart = createChart(box.current, {
      autoSize: true, layout: { background: { color: pal.bg }, textColor: pal.text, fontSize: 11 },
      grid: { vertLines: { color: pal.grid }, horzLines: { color: pal.grid } },
      timeScale: { borderColor: pal.border, timeVisible: true, secondsVisible: false, tickMarkFormatter: tickFmt, rightOffset: 4 },
      rightPriceScale: { borderColor: pal.border }, localization: { timeFormatter: fullFmt },
    });
    const candles = chart.addSeries(CandlestickSeries, { upColor: pal.up, downColor: pal.down, borderVisible: false, wickUpColor: pal.up, wickDownColor: pal.down,
      priceFormat: { type: 'price', precision: 0, minMove: 1 } });
    const ln = (color, w = 1.5) => chart.addSeries(LineSeries, { color, lineWidth: w, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
    const spans = new SpanPrim();
    candles.attachPrimitive(spans);
    h.current = { chart, candles, ema9: ln(C.ema9), ema21: ln(C.ema21), vwap: ln(C.vwap, 1.7), markers: createSeriesMarkers(candles, []), spans, lvs: [], lw, pal };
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
    const inside = (t) => t != null && t >= t0 && t <= tN;
    const clamp = (t) => (t == null ? null : Math.min(Math.max(t, t0), tN));
    const g = data.grid;
    const seg = (px, a, b, color, title, style = LineStyle.Dashed, w = 1) => {
      if (px == null || a == null || !times.length) return;
      const x0 = clamp(a), x1 = clamp(b ?? tN);
      if (x1 < x0) return;
      const s = c.chart.addSeries(LineSeries, { color, lineWidth: w, lineStyle: style, priceFormat: { type: 'price', precision: 0, minMove: 1 }, priceLineVisible: false,
        lastValueVisible: !!title, title: title || '', crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
      s.setData(x1 === x0 ? [{ time: x0, value: px }] : [{ time: x0, value: px }, { time: x1, value: px }]);
      c.lvs.push(s);
    };
    // shaded spans + markers for every trade in view
    const mk = [], spans = [];
    (trades || []).forEach((r) => {
      const te = g(r.entry_at), tx = r.exit_at ? g(r.exit_at) : null, ts = g(r.signal_t ?? r.order_at), short = isShort(r);
      const st = r.state === 'closed' ? (N(r.r_after) > 0.05 ? 'win' : N(r.r_after) < -0.05 ? 'loss' : 'be') : r.state;
      if (te != null && (inside(te) || (tx != null && inside(tx)) || (tx == null && te < t0))) {
        spans.push({ t0: Math.max(te, t0), t1: tx != null ? clamp(tx) : null, color: st === 'loss' ? 'rgba(214,69,69,0.06)' : st === 'be' ? 'rgba(138,147,158,0.07)' : 'rgba(31,157,97,0.07)' });
      }
      const hot = sig && r.id === sig.id;
      if (hot && inside(ts) && r.signal_t) mk.push({ time: ts, position: short ? 'aboveBar' : 'belowBar', shape: 'circle', color: C.sig, size: 0.6,
        text: phone ? '' : `trigger ${trigWord(r)} · limit ${f0(r.entry_limit)}` });
      if (inside(te)) mk.push({ time: te, position: short ? 'aboveBar' : 'belowBar', shape: short ? 'arrowDown' : 'arrowUp', color: short ? c.pal.down : c.pal.up,
        text: phone ? `#${r.id ?? ''}` : `${hot ? sideWord(r) : short ? 'S' : 'L'} #${r.id ?? ''} · ${f0(r.entry_fill ?? r.entry_limit)}${hot && r.entry_fill != null ? ' maker' : ''}` });
      if (tx != null && inside(tx)) mk.push({ time: tx, position: (short ? N(r.r_before) >= 0 : N(r.r_before) < 0) ? 'belowBar' : 'aboveBar', shape: 'square', size: 0.7,
        color: N(r.r_after) > 0 ? c.pal.up : N(r.r_after) < 0 ? c.pal.down : c.pal.muted, text: phone ? '' : `#${r.id} ${exitWord(r)} · ${sR(r.r_after)} after costs` });
    });
    if (sig) {   // the trade's levels: the server's marks first, the row's own fields otherwise
      const short = isShort(sig);
      const M = data.tradeId != null && data.tradeId !== sig.id ? [] : data.marks.filter((m) => m.id == null || m.id === sig.id);
      const tOrd = g(sig.order_at ?? sig.signal_t), tEnt = g(sig.entry_at) ?? tOrd, tBe = g(sig.be_at), tP = g(sig.partial_at), tEnd = sig.exit_at ? g(sig.exit_at) : null;
      const ent = N(sig.entry_fill ?? sig.entry_limit), r1 = N(sig.r_pts);
      const off = costOf(E || {}, null).be;
      const beTrig = N(sig.be_trigger) ?? N(sig.be_trigger_px) ?? (ent != null && r1 != null && N(E?.breakeven_trigger_r) != null ? ent + (short ? -1 : 1) * E.breakeven_trigger_r * r1 : null);
      const beStop = N(sig.be_stop) ?? (ent != null && off != null ? ent * (1 + (short ? -1 : 1) * off / 100) : null);
      const lvl = (re, dflt) => { const xs = M.filter((m) => re.test(m.kind) && m.px != null); return xs.length ? xs.map((m) => [m.px, m.time, m.end]) : dflt; };
      lvl(/^(entry_limit|order)$/, [[N(sig.entry_limit), tOrd, sig.entry_at ? tEnt : tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.entry, '', LineStyle.Dashed, 1));
      lvl(/^(sl|stop)$/, [[N(sig.sl_initial ?? sig.sl), tEnt, tBe ?? tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.sl, phone ? 'SL' : 'SL', LineStyle.Dashed, 1.5));
      lvl(/^(partial|target|tp)$/, [[N(sig.partial_target), tEnt, tP ?? tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.target, phone ? 'P' : 'partial'));
      if (!tBe) lvl(/^be_trigger$/, [[beTrig, tEnt, tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.be, phone ? 'BE↑' : 'BE trigger', LineStyle.Dotted));
      lvl(/^(be_stop|be|breakeven)$/, [[beStop, tBe ?? tEnt, tEnd]]).forEach(([p, a, b]) => seg(p, a, b, C.be, tBe ? 'BE stop' : '', LineStyle.SparseDotted ?? LineStyle.Dotted));
      M.filter((m) => m.kind === 'exit' && m.time !== g(sig.exit_at) && inside(m.time)).forEach((m) => mk.push({ time: m.time, position: short ? 'belowBar' : 'aboveBar', shape: 'circle', size: 0.7,
        color: c.pal.up, text: phone ? '' : m.text || `${m.reason || 'exit'} ${f0(m.px)}` }));
      // the runner trail: a stepped line through the server's trail points (only ever tightens)
      const tr = new Map(); M.filter((m) => /^(trail|runner|runner_sl|runner_trail)$/.test(m.kind) && m.px != null).forEach((m) => tr.set(m.time, m.px));
      if (!tr.size && N(sig.runner_sl) != null && tP) tr.set(tP, +sig.runner_sl);
      if (tr.size) {
        const pts = [...tr.entries()].sort((a, b) => a[0] - b[0]).map(([time, value]) => ({ time: clamp(time), value }));
        const endT = clamp(tEnd ?? tN);
        if (pts.length && endT > pts[pts.length - 1].time) pts.push({ time: endT, value: pts[pts.length - 1].value });
        const uniq = []; pts.forEach((p) => { if (uniq.length && uniq[uniq.length - 1].time === p.time) uniq[uniq.length - 1] = p; else uniq.push(p); });
        const s = c.chart.addSeries(LineSeries, { color: C.trail, lineWidth: 2, priceFormat: { type: 'price', precision: 0, minMove: 1 }, lineType: LineType?.WithSteps ?? 1, priceLineVisible: false,
          lastValueVisible: true, title: phone ? 'trail' : 'runner trail', crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
        s.setData(uniq); c.lvs.push(s);
      }
    }
    c.markers.setMarkers(mk.sort((a, b) => a.time - b.time));
    c.spans.set(spans);
    if (keep) { try { c.chart.timeScale().setVisibleLogicalRange(keep); } catch { /* ignore */ } }
    else if (times.length) { const n = times.length; try { c.chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - (phone ? 40 : 90)), to: n + 4 }); } catch { /* ignore */ } }
    c.viewKey = viewKey;
  }, [data, sig, trades, E, lw, theme, phone, viewKey]);

  const k = data?.candles?.[data.candles.length - 1];
  const lastOf = (a) => (a?.length ? a[a.length - 1].value : null);
  return <div className="scx-chart s2-chart" ref={box}>
    {k && <div className="scx-ohlc"><span>{phone ? `${tf} · ` : `BTCUSD · Delta · ${tf} · `}O {f0(k.open)} H {f0(k.high)} L {f0(k.low)} C {f0(k.close)}{!phone && data.atr != null ? ` · ATR14 ${f0(data.atr)}` : ''}</span>
      <span><i style={{ color: C.ema9 }}>EMA9 {f0(lastOf(data.ema9))}</i> <i style={{ color: C.ema21 }}>EMA21 {f0(lastOf(data.ema21))}</i> <i style={{ color: C.vwap }}>VWAP {E?.vwap_anchor === 'rolling120' ? 'rolling' : E?.vwap_anchor || ''} {f0(lastOf(data.vwap))}</i></span></div>}
    {(!data || !data.candles.length) && <div className="scx-empty muted small">{raw === undefined ? `Loading the ${tfWord(tf)} candles…` : `No ${tfWord(tf)} candles yet: they are built from the stored 1-minute candles while the feed runs.`}</div>}
  </div>;
}

// ── 1. the account tabs ──
function acctMeta(a) {
  const L = a.live;
  const t = a.today || {};
  const state = L ? (L.state === 'order' ? `limit #${L.id} resting` : `#${L.id} open`) : 'flat';
  const realised = N(t.realised_inr ?? t.net_inr);
  return `${a.enabled ? 'paper' : 'off'} · ${state} · ${realised != null && realised !== 0 ? `today ${inr(realised)} realised` : `${t.trades ?? 0} trade${t.trades === 1 ? '' : 's'} today`}`;
}
const acctName = (a) => a?.name || `${a?.timeframe || ''} account`;
function Accounts({ list, cur, pick, onCompare }) {
  return <div className="s2-acct" role="tablist">
    {list.map((a) => <button key={a.id} type="button" role="tab" aria-selected={a.id === cur} className={`a ${a.id === cur ? 'on' : ''}`} onClick={() => pick(a.id)}
      title={`account ${a.id} · ${a.timeframe} · ${a.enabled ? 'switched on' : 'switched off'}`}>
      <span className={`o ${a.enabled ? '' : 'f'}`} /><span className="nm">{acctName(a)}</span><span className="m">{acctMeta(a)}</span></button>)}
    {list.length > 1 && <button type="button" className="add" onClick={onCompare}>+ compare</button>}
    <span className="note">each account = its own paper book, settings and trade numbers</span>
  </div>;
}

// ── 2. the strip: the switch, the timeframe, the stop, the qty, the lots, the alerts; today; the effective line ──
function Strip({ a, d, atr, save, toggle, busy, phone }) {
  const E = a?.effective || {};
  const t = a?.today || {};
  const on = !!a?.enabled;
  const cst = costOf(E, a);
  const cv = N(d?.contract_value) ?? N(E.contract_value) ?? 0.001;
  const fxr = N(d?.usd_inr) ?? N(E.usd_inr);
  const qty = N(E.qty);
  const btc = qty != null ? qty * cv : null;
  const eq = N(a?.equity_inr) ?? N(E.equity_inr);
  const r1pts = E.stop_mode === 'today' ? null : atr != null && N(E.stop_atr_mult) != null ? atr * E.stop_atr_mult : null;
  const r1inr = E.sizing_mode === 'risk' ? N(E.risk_per_trade_inr) : r1pts != null && btc != null && fxr != null ? r1pts * btc * fxr : null;
  const tfMin = (TF_S[a?.timeframe] || 60) / 60;
  const [q, setQ] = useState('');
  const setQty = (v) => { const n = Math.round(Number(v)); if (n > 0 && n !== qty) save({ qty: n }); };
  const askOn = (v) => {
    if (v && !window.confirm(`Switch ${acctName(a)} ON?\n\nPAPER: every fill is simulated; nothing is sent to Delta. It trades the ${a?.timeframe} candles from the next closed candle.`)) return;
    toggle(v);
  };
  if (!a) return <div className="s2-strip"><div className="srow"><span className="muted small">No accounts on this server yet.</span></div></div>;
  return <div className="s2-strip">
    <div className="srow">
      <span className="it"><Switch on={on} disabled={busy} onChange={askOn} title={on ? 'switch off: no new entries; an open trade still manages to its exit' : 'switch on: trades from the next closed candle'} />
        <b className={on ? 'up' : 'muted'}>strategy · {on ? 'ON' : 'OFF'}</b></span><span className="sep" />
      <span className="it"><span className="k">timeframe</span>
        <select className="s2-sel mono" value={a.timeframe || E.timeframe || ''} disabled={busy} onChange={(e) => save({ timeframe: e.target.value })} aria-label="timeframe">
          {TFS.map((x) => <option key={x} value={x}>{x}</option>)}</select></span><span className="sep" />
      <span className="it"><span className="k">stop</span><Seg small opts={[['atr', `${fx(E.stop_atr_mult ?? 1.5, 1)}× ATR`], ['today', "today's rule"]]} v={E.stop_mode} set={(v) => { if (!busy && v !== E.stop_mode) save({ stop_mode: v }); }} /></span><span className="sep" />
      <span className="it"><span className="k">qty</span>
        <input className="s2-box mono" inputMode="numeric" value={q !== '' ? q : qty ?? ''} disabled={busy || E.sizing_mode === 'risk'} aria-label="qty in contracts"
          title={E.sizing_mode === 'risk' ? 'risk mode: the qty comes from the risk per trade' : 'contracts per trade (1,000 = 1 BTC) · Enter or click away to save'}
          onChange={(e) => setQ(e.target.value)} onBlur={() => { if (q !== '') setQty(q); setQ(''); }} onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }} />
        <span className="rs">{E.sizing_mode === 'risk' ? `risk ${inr(E.risk_per_trade_inr, false)} / trade` : <>contracts = <b className="mono">{btc != null ? `${+btc.toFixed(4)} BTC` : '—'}</b></>}</span></span><span className="sep" />
      <span className="it"><span className="k">lots</span><Seg small opts={[['single_with_runner', 'single + runner'], ['two_lots', 'two lots']]} v={E.lots_mode} set={(v) => { if (!busy && v !== E.lots_mode) save({ lots_mode: v }); }} /></span><span className="sep" />
      <span className="it"><span className="k">alerts</span><Seg small opts={ALERTS} v={E.alerts} set={(v) => { if (!busy && v !== E.alerts) save({ alerts: v }); }} /></span>
    </div>
    <div className="srow r2">
      <span className="it mono"><span className="k">today</span> trades <b>{t.trades ?? 0} / {t.max_trades ?? E.max_trades_per_day ?? '—'}</b> · loss <b className={tone(t.loss_r)}>{sR(t.loss_r, 1)}</b> / {fx(t.loss_limit_r ?? E.daily_loss_limit_r, 0)}R limit ·
        cooldown {N(t.cooldown_bars_left) ? <b className="warn">{t.cooldown_bars_left} bar{t.cooldown_bars_left === 1 ? '' : 's'}</b> : <b className="muted">—</b>}{!phone && <span className="rs"> ({E.cooldown_bars ?? '—'} bars after an exit)</span>}</span>
      <span className="it end"><span className="scx-mode paper">PAPER</span><span className="rs">equity</span><b className="mono">{inr(eq, false)}</b>
        {r1inr != null && <span className="rs">· 1R now ≈ <span className="mono">{inr(r1inr, false)}</span>{eq ? ` (${fx(r1inr / eq * 100)} %)` : ''}</span>}</span>
    </div>
    <div className="eff"><span className="k">effective</span>
      limit valid <b>{E.limit_valid_bars ?? '—'} bars</b><span className="d">·</span>
      max hold <b>{E.max_hold_bars ?? '—'} bars{N(E.max_hold_bars) != null ? ` (${durWord(E.max_hold_bars * tfMin)})` : ''}</b><span className="d">·</span>
      cooldown <b>{E.cooldown_bars ?? '—'} bars</b><span className="d">·</span>VWAP anchor <b>{OPT_WORD[E.vwap_anchor] || E.vwap_anchor || '—'}</b><span className="d">·</span>
      min 1R <b>{pct(cst.minR)}</b> (costs <b>{pct(cst.rt, 3)}</b> / max <b>{fx(cst.mc)}R</b>)<span className="d">·</span>
      BE at <b>+{fx(E.breakeven_trigger_r, 1)}R</b> to entry ± <b>{pct(cst.be, 3)}</b><span className="d">·</span>
      {E.lots_mode === 'two_lots' ? <>lots <b>two lots</b> · target <b>{fx(E.target_r, 1)}R</b></> : <>partial <b>{fx(E.partial_pct, 0)} %</b> at <b>{fx(E.target_r, 1)}R</b><span className="d">·</span>runner trail <b>{fx(E.runner_trail_atr, 1)}× ATR</b></>}
      <span className="d">·</span><span className="s2-cfg" title="config_hash: short sha1 of the effective settings">config #{a.config_hash || '—'}</span></div>
  </div>;
}

// ── 3. the live trade ──
const nextFunding = (nowS) => { const h8 = 8 * 3600; return Math.floor(nowS / h8) * h8 + h8; };
function LiveCard({ s, a, d, last, now, onFlat, busy }) {
  const E = a?.effective || {};
  const short = isShort(s), dir = short ? -1 : 1;
  const cst = costOf(E, a);
  const order = s.state === 'order';
  const ent = N(s.entry_fill ?? s.entry_limit), r1 = N(s.r_pts);
  const lp = N(s.ltp ?? a?.ltp ?? d?.ltp ?? last);
  const rNow = N(s.r_now) ?? (lp != null && ent != null && r1 ? dir * (lp - ent) / r1 : null);
  const cv = N(s.contract_value) ?? N(d?.contract_value) ?? 0.001;
  const qBtc = N(s.qty) != null ? s.qty * cv : null;
  const usdR = r1 != null && qBtc != null ? r1 * qBtc : null;
  const fxr = N(d?.usd_inr) ?? N(E.usd_inr);
  const beTrig = N(s.be_trigger) ?? N(s.be_trigger_px) ?? (ent != null && r1 != null && N(E.breakeven_trigger_r) != null ? ent + dir * E.breakeven_trigger_r * r1 : null);
  const beStop = N(s.be_stop) ?? (ent != null && cst.be != null ? ent * (1 + dir * cst.be / 100) : null);
  const beArmed = !!s.be_at;
  const partDone = s.state === 'partial' || !!s.partial_at;
  const fees = (N(s.fees_maker) ?? 0) + (N(s.fees_taker) ?? 0), gst = N(s.gst) ?? 0, slip = N(s.slippage_cost) ?? 0;
  const paid = N(s.costs_so_far_usd) ?? fees + gst + slip;
  const paidR = N(s.costs_so_far_r) ?? (usdR ? paid / usdR : null);
  const exAll = N(s.exit_cost_est_usd);
  const value = lp != null && qBtc != null ? lp * qBtc * (partDone && N(s.qty_partial) != null ? (s.qty - s.qty_partial) / s.qty : 1) : null;
  const exTaker = N(s.exit_fee_est_usd) ?? (value != null && N(E.fee_taker_pct) != null ? value * E.fee_taker_pct / 100 : null);
  const exGst = exTaker != null ? exTaker * (N(E.gst_on_fees_pct) ?? 0) / 100 : null;
  const exSlip = value != null && N(E.slippage_pct) != null ? value * E.slippage_pct / 100 : null;
  const fund = N(s.funding_est_usd) ?? N(s.funding);
  const nf0 = toUnix(s.next_funding_at); const nf = nf0 != null && nf0 > now ? nf0 : nextFunding(now);
  const toGo = (px) => (lp != null && px != null ? Math.abs(px - lp) : null);
  const maxHold = N(s.max_hold_bars) ?? N(E.max_hold_bars);
  const tr = N(s.target_r) ?? N(E.target_r) ?? 1.5;
  const toPart = N(s.pts_to_partial) ?? toGo(s.partial_target);
  const toBe = N(s.pts_to_be) ?? toGo(beTrig);
  const rAft = N(s.r_now_after_costs) ?? N(s.r_after);
  const unr = N(s.unrealised_inr) ?? N(s.net_inr);
  const maker = s.entry_maker ?? E.entry_order !== 'market';
  // the R bar: −1R (stop) … +target R; entry at 1/(1+tr)
  const posR = (r) => `${Math.max(0, Math.min(100, ((r + 1) / (1 + tr)) * 100))}%`;
  const phase = order ? 'limit resting' : partDone ? 'runner' : beArmed ? 'BE armed' : 'before partial';
  return <div className={`scx-card s2-card ${short ? 'short' : 'long'}`}>
    <div className="hd"><span className="dot" /><span className="side">{sideWord(s)}</span><b className="mono">#{s.id ?? ''}</b><span className="scx-chip">{s.timeframe || a?.timeframe}</span><Trig r={s} />
      <span className="rs">{trigWord(s).replace(/^[AB] · /, '')} · signal {lab(s, 'signal_t')}{s.entry_at ? ` · filled ${lab(s, 'entry_at')}` : ''} IST</span><span className="scx-mode paper">PAPER</span>
      {s.config_hash && <span className="s2-cfg">#{s.config_hash}</span>}
      <span className="r"><span className="scx-chip w">live · updates each tick{lp != null ? <> · last <span className="mono">{f0(lp)}</span></> : ''}</span>
        <button type="button" className="btn ghost small" disabled={busy} onClick={onFlat} title="close it now at the market (taker; reason: owner)">Close now…</button></span></div>
    <div className="s2-tiles">
      <div className="tile"><div className="l">Entry · {E.entry_order === 'market' ? 'market' : 'limit'}</div><div className="v mono">{f0(s.entry_limit ?? ent)}</div>
        <div className="s">{order ? <>resting · <b>not filled yet</b></> : <>filled <b className="mono">{f0(s.entry_fill)}</b> · <b>{maker ? 'maker' : 'taker'}</b> · {f0(s.qty)} ct</>}</div>
        <div className="f">order at {lab(s, 'order_at')} · valid {E.limit_valid_bars ?? '—'} bars{order && s.expires_label ? ` (to ${s.expires_label})` : ''}</div></div>
      <div className="tile"><div className="l">Stop</div><div className="v down mono">{f0(s.sl)}</div>
        <div className="s">{E.stop_mode === 'today' ? "today's rule" : `${fx(E.stop_atr_mult, 1)}× ATR`} → 1R <b className="mono">{f0(r1)} pts = {pct(s.r_pct)}</b></div>
        <div className="f">stop-market · taker + {pct(E.slippage_pct)} slip if hit</div></div>
      <div className="tile"><div className="l">{E.lots_mode === 'two_lots' ? 'Lot A target' : 'Partial target'} · {fx(tr, 1)}R</div><div className="v up mono">{f0(s.partial_fill ?? s.partial_target)}</div>
        <div className="s">{partDone ? <>filled {lab(s, 'partial_at')} · {f0(s.qty_partial)} ct</> : <>close {f0(s.qty_partial)} ct ({fx(E.partial_pct, 0)} %) · limit, maker</>}</div>
        <div className="f">{partDone ? 'the rest runs on the trail' : toPart != null ? `${f0(toPart)} pts away` : '—'}</div></div>
      <div className="tile"><div className="l">Breakeven</div><div className="v mono">{f0(beTrig)} <span className="muted sm">→</span> {f0(beStop)}</div>
        <div className="s">trigger +{fx(E.breakeven_trigger_r, 1)}R → stop to entry ± {pct(cst.be, 3)}</div>
        <div className="f">{beArmed ? `armed ${lab(s, 'be_at')}` : toBe != null ? `not armed yet · ${f0(toBe)} pts to go` : 'not armed yet'}</div></div>
      <div className="tile cur"><div className="l">Phase</div><div className="v">{phase}</div>
        <div className="s">{partDone ? <>runner SL <b className="mono">{f0(s.runner_sl)}</b> · best close {f0(s.runner_best_close)}</> : order ? 'cancelled if not filled in time' : <>next: partial {f0(s.partial_target)} · then runner</>}</div>
        <div className="f">runner trails {fx(E.runner_trail_atr, 1)}× ATR{N(s.gate_json && json(s.gate_json).atr14) != null ? ` (≈ ${f0(json(s.gate_json).atr14 * E.runner_trail_atr)} pts)` : ''}</div></div>
      <div className="tile"><div className="l">R now</div><div className={`v mono ${tone(rNow)}`}>{order ? '—' : sR(rNow)}</div>
        <div className="s">{lp != null && ent != null ? <>{sN(N(s.pts_now) ?? dir * (lp - ent), 0)} pts · after costs so far <b className="mono">{sR(rAft)}</b></> : '—'}</div>
        <div className="f">unrealised {inr(unr)} · bars {s.bars_held ?? 0} / {maxHold ?? '—'}</div>
        <div className="prog"><i style={{ width: `${maxHold ? Math.min(100, (N(s.bars_held) ?? 0) / maxHold * 100) : 0}%` }} /></div></div>
      <div className="tile cost"><div className="l">Costs so far</div><div className="v mono">{usd(paid)} <span className="muted sm">= {fx(paidR)}R</span></div>
        <div className="s">{fees || gst ? <>fee {N(s.fees_taker) ? 'maker + taker' : maker ? 'maker' : 'taker'} {usd(fees)} + GST {usd(gst)}{slip ? ` + slip ${usd(slip)}` : ''}</> : <>entry fee ({maker ? 'maker' : 'taker'}) + GST{N(s.funding) ? ' + funding' : ''}</>}</div>
        <div className="f">{exAll != null ? <>exit est. taker + GST + slip ≈ {usd(exAll)}{usdR ? ` (${fx(exAll / usdR)}R)` : ''}</> : <>exit est. taker {usd(exTaker)} + GST {usd(exGst)} + slip {usd(exSlip)}</>}</div></div>
      <div className="tile cost"><div className="l">Funding</div><div className={`v mono ${fund > 0 ? 'down' : fund < 0 ? 'up' : ''}`} title="positive = paid, negative = received">{usd(fund == null ? null : -fund, true)} <span className="muted sm">{N(s.funding_est_usd) != null ? 'est.' : 'so far'}</span></div>
        <div className="s">next {s.next_funding_label && nf === nf0 ? s.next_funding_label : clk(nf)} IST · in {Math.max(0, Math.round((nf - now) / 60))} min</div>
        <div className="f">{short ? 'shorts receive' : 'longs pay'} a positive rate{usdR && fund != null ? ` · ${fx(Math.abs(fund) / usdR)}R` : ''}{fxr ? ` · ₹ at ${fxr}` : ''}</div></div>
    </div>
    {!order && rNow != null && <div className="s2-rbar" style={{ background: `linear-gradient(90deg, var(--s2-red) 0, var(--s2-red) ${posR(0)}, var(--s2-green) ${posR(0)}, var(--s2-green) 100%)` }}>
      <i style={{ left: 0, background: 'var(--bad)' }} /><span className="lb down" style={{ left: 0, transform: 'none' }}>stop −1R</span>
      <i style={{ left: posR(0), background: C.entry }} /><span className="lb" style={{ left: posR(0), color: C.entry }}>entry 0</span>
      <i className="now" style={{ left: posR(rNow) }} /><span className="lb b" style={{ left: posR(rNow) }}>now {sR(rNow, 1)}</span>
      {N(E.breakeven_trigger_r) != null && E.breakeven_trigger_r < tr && <><i style={{ left: posR(E.breakeven_trigger_r), background: 'var(--muted)' }} /><span className="lb nbe muted" style={{ left: posR(E.breakeven_trigger_r) }}>BE +{fx(E.breakeven_trigger_r, 1)}R</span></>}
      <i style={{ left: '100%', marginLeft: -2, background: 'var(--ok)' }} /><span className="lb up" style={{ left: '100%', transform: 'translateX(-100%)' }}>partial +{fx(tr, 1)}R</span>
    </div>}
  </div>;
}

// ── 5. the trades (wide table + phone cards) ──
const stOf = (r) => (r.state === 'open' || r.state === 'partial' || r.state === 'order' ? 'open' : r.state === 'cancelled' ? 'be'
  : r.tone === 'win' || r.tone === 'loss' ? r.tone : r.tone ? 'be' : N(r.r_after) > 0 ? 'win' : N(r.r_after) < 0 ? 'loss' : 'be');
const isOpen = (r) => ['open', 'partial', 'order'].includes(r.state);
const rAfter = (r) => N(r.r_after) ?? (isOpen(r) ? N(r.r_now_after_costs) : null);
const rBefore = (r) => N(r.r_before) ?? (isOpen(r) ? N(r.r_now) : null);
const netInr = (r) => N(r.net_inr) ?? (isOpen(r) ? N(r.unrealised_inr) : null);
const costR = (r) => N(r.cost_r) ?? (isOpen(r) ? N(r.costs_so_far_r) : null);
function exitText(r) {
  if (r.state === 'order') return <><span className="run">limit resting</span> · {f0(r.entry_limit)}</>;
  if (r.state === 'cancelled') return <span className="muted">cancelled · not filled in time</span>;
  if (isOpen(r)) {
    return r.partial_at || r.state === 'partial'
      ? <><span className="run">open</span> · partial {f0(r.partial_fill)} <span className="rs">({f0(r.qty_partial)} ct)</span> · runner SL {f0(r.runner_sl)}</>
      : <><span className="run">open</span> · partial {f0(r.partial_target)} pending · SL {f0(r.sl)}</>;
  }
  const w = exitWord(r);
  const lvl = /stop|breakeven/.test(w) ? r.sl : /trail/.test(w) ? r.runner_sl : null;
  const tail = <>{w} {lvl != null ? <>{f0(lvl)} <span className="rs">→ fill {f0(r.exit_fill)}{/stop|breakeven|trail|max/.test(w) ? ' · taker' : ''}</span></> : f0(r.exit_fill)}{r.be_at && /breakeven/.test(w) ? <span className="rs"> (BE armed {lab(r, 'be_at')})</span> : null}</>;
  return r.partial_fill != null ? <>partial {f0(r.partial_fill)} <span className="rs">({f0(r.qty_partial)} ct)</span> · {tail}</> : tail;
}
const costRows = (r) => [['fee maker', r.fees_maker], ['fee taker', r.fees_taker], ['GST on fees', r.gst], ['slippage', r.slippage_cost], [N(r.funding) < 0 ? 'funding received' : 'funding', r.funding]]
  .filter(([k, v]) => N(v) != null && (+v !== 0 || k === 'fee maker'));
const costUsd = (r) => costRows(r).reduce((t, [, v]) => t + (N(v) ?? 0), 0);
function withDays(rows) {   // newest first, a divider before each older IST day
  const out = []; let last = null; const today = dayKey(Date.now() / 1000);
  rows.forEach((r) => { const k = dayKey(r.entry_at ?? r.order_at ?? r.signal_t); if (k !== last && k !== today && k) out.push({ div: r.day_label || dayWord(r.entry_at ?? r.order_at ?? r.signal_t) }); last = k; out.push(r); });
  return out;
}
const COLS = [['#', 50], ['Time IST', 84], ['Side', 66], ['Trig', 52], ['1R %', 70, 1], ['Entry order / fill', 150, 1], ['Exits · price · reason', 0], ['R before costs', 80, 1],
  ['Costs R', 74, 1], ['R after costs', 80, 1], ['₹ net', 96, 1], ['Bars', 66, 1], ['Config', 72]];
function TradesTable({ rows, a, sel, onSel, onTip }) {
  const E = a?.effective || {};
  return <table className="ftab s2-tab"><colgroup>{COLS.map(([h, w]) => <col key={h} style={w ? { width: w } : undefined} />)}</colgroup>
    <thead><tr>{COLS.map(([h, , n]) => <th key={h} className={n ? 'n' : ''} title={h === 'Costs R' ? 'hover a value for the breakdown' : h}>{h}</th>)}</tr></thead>
    <tbody>{withDays(rows).map((r, i) => (r.div ? <tr key={`d${i}`} className="grp"><td colSpan={COLS.length}>{r.div}</td></tr> : (() => {
      const st = stOf(r), open = isOpen(r);
      return <tr key={r.id ?? i} className={`r-${st} click ${sel === r.id ? 'sel' : ''}`} onClick={() => onSel(r.id)} title="show this trade on the chart">
        <td>{r.id}</td><td>{r.entry_at ? lab(r, 'entry_at') : lab(r, 'signal_t')}</td><td><b className={isShort(r) ? 'down' : 'up'}>{sideWord(r)}</b></td><td><Trig r={r} /></td>
        <td className="n">{pct(r.r_pct)}</td>
        <td className="n"><span className="mono">{f0(r.entry_limit)} / <b>{r.entry_fill != null ? f0(r.entry_fill) : '—'}</b></span><span className="sub">{r.entry_fill != null ? (E.entry_order === 'market' ? 'taker' : 'maker') : r.state === 'cancelled' ? 'not filled' : 'resting'}</span></td>
        <td className="ell s2-ex">{exitText(r)}</td>
        <td className={`n ${tone(rBefore(r))}`}>{sR(rBefore(r))}</td>
        <td className="n"><span className="s2-costc warn" onMouseEnter={(e) => onTip(r, e)} onMouseLeave={() => onTip(null)}>{costR(r) == null ? '—' : `−${fx(Math.abs(costR(r)))}R`}</span></td>
        <td className="n"><b className={open ? 'run' : tone(rAfter(r))}>{sR(rAfter(r))}{open ? '*' : ''}</b></td>
        <td className={`n ${open ? 'run' : tone(netInr(r))}`}>{inr(netInr(r))}</td>
        <td className="n">{open ? `${r.bars_held ?? 0} / ${E.max_hold_bars ?? '—'}` : r.bars_held ?? '—'}</td>
        <td><span className={`s2-cfg ${r.config_hash && r.config_hash !== a?.config_hash ? 'old' : ''}`}>#{r.config_hash || '—'}</span></td></tr>;
    })()))}</tbody></table>;
}
function TradesStacked({ rows, a, sel, onSel }) {
  const E = a?.effective || {};
  return <div className="s2-stk">{withDays(rows).map((r, i) => (r.div ? <div key={`d${i}`} className="dv">{r.div}</div> : (() => {
    const st = stOf(r), open = isOpen(r);
    return <div key={r.id ?? i} className={`sr r-${st} ${sel === r.id ? 'sel' : ''}`} onClick={() => onSel(r.id)}>
      <div className="a"><span>#{r.id} · <b className={isShort(r) ? 'down' : 'up'}>{sideWord(r)}</b> · <Trig r={r} /> · <span className="mono">{r.entry_at ? lab(r, 'entry_at') : lab(r, 'signal_t')}</span></span>
        <span>{open ? <span className="run mono">open {sR(rAfter(r))}*</span> : <b className={`${tone(rAfter(r))} mono`}>{sR(rAfter(r))} · {inr(netInr(r))}</b>}</span></div>
      <div className="b"><span>entry <b>{f0(r.entry_fill ?? r.entry_limit)}</b> {r.entry_fill != null ? 'maker' : 'resting'}</span><span>1R <b>{pct(r.r_pct)}</b> · bars <b>{open ? `${r.bars_held ?? 0} / ${E.max_hold_bars ?? '—'}` : r.bars_held ?? '—'}</b></span>
        <span className="w">{exitText(r)}</span>
        <span>before <b className={tone(rBefore(r))}>{sR(rBefore(r))}</b></span><span>costs <b className="warn">{costR(r) == null ? '—' : `−${fx(Math.abs(costR(r)))}R`}</b></span>
        <span className="w">{costRows(r).map(([k, v]) => `${k} ${usd(v)}`).join(' · ') || 'no costs yet'} · <span className={`s2-cfg ${r.config_hash && r.config_hash !== a?.config_hash ? 'old' : ''}`}>#{r.config_hash || '—'}</span></span></div>
    </div>;
  })()))}</div>;
}
function CostTip({ tip }) {
  if (!tip) return null;
  const r = tip.r;
  const total = costUsd(r);
  const x = Math.min(tip.x, window.innerWidth - 270);
  return <div className="s2-tip" style={{ left: Math.max(8, x), top: tip.y + 14 }}>
    <div className="h">#{r.id} costs · 1R = {f0(r.r_pts)} pts</div>
    {costRows(r).map(([k, v]) => <div key={k}><span>{k}</span><span>{usd(v)}</span></div>)}
    {!costRows(r).length && N(r.costs_so_far_usd) != null && <div><span>so far (entry fee + GST, funding)</span><span>{usd(r.costs_so_far_usd)}</span></div>}
    <div className="tt"><span>total {usd(costRows(r).length ? total : r.costs_so_far_usd)}</span><span>{costR(r) == null ? '—' : `${fx(costR(r))}R`}</span></div></div>;
}

// ── 6. the skipped signals ──
function Skipped({ list, phone }) {
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(false);
  const counts = {};
  list.forEach((s) => { const k = skipName(s.reason); counts[k] = (counts[k] || 0) + 1; });
  const shown = all ? list : list.slice(0, 6);
  return <div className="scx-fold s2-skip">
    <button type="button" className="fh" onClick={() => setOpen(!open)} aria-expanded={open}><span>{open ? '▾' : '▸'}</span><b>Skipped signals</b><span className="scx-chip">{list.length}</span>
      <span className="m">newest first</span>{!phone && <span className="m r">{Object.entries(counts).map(([k, n]) => `${k} ${n}`).join(' · ') || 'none'}</span>}</button>
    {open && (list.length ? (phone
      ? <div className="s2-stk">{shown.map((s, i) => <div key={s.id ?? i} className="sr sk"><div className="a"><span className="mono">{dayKey(s.t) !== dayKey(Date.now() / 1000) && !/\d{1,2} \w{3}/.test(s.time_label || s.t_label || '') ? `${dayWord(s.t)} ` : ''}{lab(s, 't')}</span><span><b className={isShort(s) ? 'down' : 'up'}>{sideWord(s)}</b> · <Trig r={s} /></span></div>
        <div className="c"><span className={`s2-rc ${skipKind(s.reason)}`}>{skipText(s)}</span></div></div>)}</div>
      : <table className="ftab s2-sk"><colgroup><col style={{ width: 150 }} /><col style={{ width: 90 }} /><col style={{ width: 60 }} /><col /></colgroup>
        <thead><tr><th>Time IST</th><th>Side</th><th>Trig</th><th>Reason</th></tr></thead>
        <tbody>{shown.map((s, i) => <tr key={s.id ?? i}><td>{dayKey(s.t) !== dayKey(Date.now() / 1000) && !/\d{1,2} \w{3}/.test(s.time_label || s.t_label || '') ? `${dayWord(s.t)} ` : ''}{lab(s, 't')}</td>
          <td><b className={isShort(s) ? 'down' : 'up'}>{sideWord(s)}</b></td><td><Trig r={s} /></td>
          <td className="ell"><span className={`s2-rc ${skipKind(s.reason)}`}>{skipText(s)}</span></td></tr>)}</tbody></table>)
      : <p className="muted small rempty">No skipped signals.</p>)}
    {open && list.length > 6 && <button type="button" className="btn ghost small s2-more" onClick={() => setAll(!all)}>{all ? 'show fewer' : `+ ${list.length - 6} more · show all`}</button>}
  </div>;
}

// ── 7. the report + the compare table ──
const PERIODS = [['1d', '1 d'], ['7d', '7 d'], ['all', 'all']];
const EXIT_COL = { stop: 'var(--bad)', breakeven: '#9aa3ad', runner_trail: 'var(--ok)', partial: '#7cc8a3', max_hold: '#b7791f', target: 'var(--ok)', owner: '#5b6cff', day_end: '#5b6cff' };
const SKIP_COL = { small: '#e0a62e', gate: '#8a72e0', gap: '#9aa3ad', lim: 'var(--bad)' };
const entriesOf = (o) => (Array.isArray(o) ? o.map((x) => [x.reason ?? x.key ?? x.name, x.n ?? x.count ?? x.value]) : Object.entries(o || {}));
function HBars({ rows }) {
  const mx = Math.max(1, ...rows.map((r) => N(r[1]) ?? 0));
  return <div className="s2-hb">{rows.map(([k, v, c]) => <React.Fragment key={k}><span className="k">{k}</span><span className="t"><i style={{ width: `${(N(v) ?? 0) / mx * 100}%`, background: c }} /></span><span className="c mono">{v ?? 0}</span></React.Fragment>)}</div>;
}
const pc = (v) => (N(v) == null ? '—' : `${Math.round(v)} %`);
const splitRow = (label, x) => <tr key={label}><td>{label}</td><td className="n">{x?.trades ?? '—'}</td><td className="n">{pc(x?.win_rate_after)}</td>
  <td className={`n ${tone(x?.avg_r_after)}`}>{sN(x?.avg_r_after)}</td><td className={`n ${tone(x?.total_r_after)}`}>{sN(x?.total_r_after, 1)}</td></tr>;
const stamp2 = (v) => { const u = toUnix(v); return u == null ? '' : `${dayWord(u)} ${clk(u)}`; };
// GET /scalp2/report → one flat shape: {results, split: {side, trigger}, runner_extra: {r, runners}, skips: {by_reason}} or already flat
function normRep(rep) {
  if (!rep) return {};
  const res = rep.results || {};
  const sp = rep.split || {};
  const re = rep.runner_extra;
  const R = { ...rep, ...res };
  R.by_side = rep.by_side || sp.side || {};
  R.by_trigger = rep.by_trigger || sp.trigger || {};
  R.long = rep.long ?? R.by_side.long?.trades; R.short = rep.short ?? R.by_side.short?.trades;
  if (R.win_rate_before == null && N(res.wins_before) != null && res.trades) R.win_rate_before = 100 * res.wins_before / res.trades;
  if (re && typeof re === 'object') { R.runner_extra_r = re.r; R.runners = re.runners; }
  R.skips_by_reason = rep.skips_by_reason || rep.skips?.by_reason || {};
  R.from_label = rep.from_label || (rep.since != null ? stamp2(rep.since) : rep.period === 'all' ? 'all time' : '');
  R.to_label = rep.to_label || (rep.until != null ? stamp2(rep.until) : '');
  return R;
}
function Report({ a, rep, cmp, period, setPeriod, err, cmpRef, phone }) {
  const R = normRep(rep);
  const kpi = (l, v, s, c = '') => <div className="kpi"><div className="l">{l}</div><div className={`v mono ${c}`}>{v}</div><div className="s">{s}</div></div>;
  const cp = R.cost_parts || {};
  const exits = entriesOf(R.exits_by_reason).filter(([k]) => k != null && k !== 'null').map(([k, v]) => [EXIT[k] || String(k).replace(/_/g, ' '), v, EXIT_COL[k] || '#9aa3ad']);
  const skips = entriesOf(R.skips_by_reason).map(([k, v]) => [skipName(k), v, SKIP_COL[skipKind(k)]]);
  const nSk = skips.reduce((t, [, v]) => t + (N(v) ?? 0), 0);
  const by = R.by_side || {}, bt = R.by_trigger || {};
  const crows = Array.isArray(cmp?.rows) ? cmp.rows : Array.isArray(cmp) ? cmp : [];
  const days = period === '1d' ? 1 : period === '7d' ? 7 : 3650;
  const C2 = [['trades', (x) => x.trades ?? '—'], ['avg 1R %', (x) => pct(x.avg_r_pct)], ['win rate after costs', (x) => pc(x.win_rate_after)],
    ['avg R before costs', (x) => sN(x.avg_r_before), (x) => tone(x.avg_r_before)], ['avg costs R', (x) => (N(x.avg_cost_r) == null ? '—' : `−${fx(Math.abs(x.avg_cost_r))}`), () => 'warn'],
    ['avg R after costs', (x) => sN(x.avg_r_after), (x) => tone(x.avg_r_after)], ['total R after', (x) => sN(x.total_r_after, 1), (x) => tone(x.total_r_after)],
    ['max DD R', (x) => sN(-Math.abs(N(x.max_dd_r) ?? 0), 1), () => 'down'], ['₹ net', (x) => inr(x.net_inr), (x) => tone(x.net_inr)]];
  return <div className="rpanel s2-rep">
    <div className="ph"><b>Report · {acctName(a)}</b><Seg small opts={PERIODS} v={period} set={setPeriod} />
      {!phone && <span className="m">{R.from_label ? `${R.from_label} → ${R.to_label || 'now'} IST · ` : ''}closed trades only{Array.isArray(R.open_not_counted) && R.open_not_counted.length ? ` · #${R.open_not_counted.join(', #')} open not counted` : ''}</span>}
      <span className="r">{a && <a className="btn ghost small" href={api.scalp2ExportUrl({ account: a.id, days })} download title="every trade field of this account, this period">⤓ CSV</a>}</span></div>
    {err && !rep ? <p className="muted small rempty">The report is not on this server yet ({err}).</p> : <div className="s2-repg">
      <div className="col"><h5>results</h5><div className="s2-kpis">
        {kpi('trades', R.trades ?? '—', `long ${R.long ?? by.long?.trades ?? '—'} · short ${R.short ?? by.short?.trades ?? '—'}`)}
        {kpi('win rate after costs', pc(R.win_rate_after), `${R.wins_after ?? '—'} / ${R.trades ?? '—'} · before costs ${pc(R.win_rate_before)}`)}
        {kpi('avg R before costs', sR(R.avg_r_before), `avg 1R ${pct(R.avg_r_pct)}`, tone(R.avg_r_before))}
        {kpi('avg costs R', N(R.avg_cost_r) == null ? '—' : `−${fx(Math.abs(R.avg_cost_r))}R`, cp.fees_gst_r != null ? `fees+GST ${fx(cp.fees_gst_r)} · slip ${fx(cp.slippage_r)} · funding ${fx(cp.funding_r)}` : 'fees + GST + slippage + funding', 'warn')}
        {kpi('avg R after costs', sR(R.avg_r_after), 'expectancy per trade', tone(R.avg_r_after))}
        {kpi('total R after costs', sR(R.total_r_after, 1), `${inr(R.net_inr)} net`, tone(R.total_r_after))}
        {kpi('max drawdown', N(R.max_dd_r) == null ? '—' : sR(-Math.abs(R.max_dd_r), 1), R.max_dd_from_label ? `${R.max_dd_from_label} → ${R.max_dd_to_label || ''}` : 'R after costs, closed trades in order', 'down')}
        {kpi('runner extra vs all-at-partial', sR(R.runner_extra_r, 1), `${R.runners ?? 0} runners${N(R.runners) ? ` · ${sR(R.runner_extra_r / R.runners)} each` : ''}`, tone(R.runner_extra_r))}
      </div></div>
      <div className="col"><h5>exits by reason</h5>{exits.length ? <HBars rows={exits} /> : <p className="muted small">no closed trades in this period</p>}
        <h5>skips by reason · {nSk}</h5>{skips.length ? <HBars rows={skips} /> : <p className="muted small">no skips in this period</p>}</div>
      <div className="col" ref={cmpRef}><h5>split</h5><table className="s2-mini"><colgroup><col /><col style={{ width: 58 }} /><col style={{ width: 70 }} /><col style={{ width: 70 }} /><col style={{ width: 60 }} /></colgroup>
        <thead><tr><th /><th className="n">trades</th><th className="n">win % after</th><th className="n">avg R after</th><th className="n">total R</th></tr></thead>
        <tbody>{splitRow('long', by.long)}{splitRow('short', by.short)}{splitRow('trigger A · EMA9 rejection / bounce', bt.A)}{splitRow('trigger B · 5-bar breakdown / breakout', bt.B)}</tbody></table>
        <h5 className="mt">compare accounts · {PERIODS.find(([k]) => k === period)?.[1]}</h5>
        {crows.length ? <><table className="s2-mini s2-cmp"><colgroup><col />{crows.map((x, i) => <col key={i} style={{ width: phone ? 72 : 92 }} />)}</colgroup>
          <thead><tr><th />{crows.map((x, i) => <th key={i} className={`n ${x.key === a?.id ? 'hl' : ''}`} title={x.note || ''}>{x.label || x.key}{x.note && !phone ? <span className="sub">{x.note}</span> : ''}</th>)}</tr></thead>
          <tbody>{C2.map(([l, f, t]) => <tr key={l}><td>{l}</td>{crows.map((x, i) => <td key={i} className={`n ${x.key === a?.id ? 'hl' : ''} ${t ? t(x) : ''}`}>{f(x)}</td>)}</tr>)}</tbody></table>
          <div className="note">{cmp?.note || 'old settings = the v1 1-minute rules replayed on the same stored 1m candles with today\'s cost model'}</div></>
          : <p className="muted small">{cmp === null ? 'compare not on this server yet' : 'loading…'}</p>}</div>
    </div>}
  </div>;
}

// ── 8. the settings (every parameter; PUT /api/crypto/scalp2/settings {account, values}; Reset → {account, reset: true}) ──
function Settings({ a, saveVals, reset, busy }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(null);
  const [msg, setMsg] = useState('');
  useEffect(() => { setDraft(null); setMsg(''); }, [a?.id]);
  const E = a?.effective || {};
  const cur = draft || E;
  const known = new Set(SETS.map(([k]) => k));
  const extra = Object.keys(E).filter((k) => !known.has(k) && (typeof E[k] !== 'object' || E[k] === null));
  const rows = [...SETS.filter(([k]) => k in E || k === 'timeframe'), ...extra.map((k) => [k, k.replace(/_/g, ' '), typeof E[k] === 'boolean' ? 'bool' : typeof E[k] === 'number' ? 'num' : 'text', 'other'])];
  const changed = rows.map(([k]) => k).filter((k) => draft && String(draft[k] ?? '') !== String(E[k] ?? ''));
  const set = (k, v) => setDraft({ ...(draft || E), [k]: v });
  const cst = costOf(E, a);
  const go = async () => {
    const kinds = Object.fromEntries(rows.map(([k, , kind]) => [k, kind]));
    const bad = changed.filter((k) => kinds[k] === 'num' && cur[k] !== '' && cur[k] != null && Number.isNaN(+cur[k]));
    if (bad.length) { setMsg(`not a number: ${bad.join(', ')}`); return; }
    const vals = Object.fromEntries(changed.map((k) => [k, kinds[k] === 'num' ? (cur[k] === '' || cur[k] == null ? null : +cur[k]) : kinds[k] === 'bool' ? !!cur[k] : cur[k]]));
    const r = await saveVals(vals);
    if (r.ok) { setDraft(null); setMsg('Saved · applies from the next signal · a new config #'); } else setMsg(r.why);
  };
  const doReset = async () => {
    if (!window.confirm(`Reset every setting of ${acctName(a)} to the defaults in code?`)) return;
    const r = await reset();
    if (r.ok) { setDraft(null); setMsg('Defaults restored'); } else setMsg(r.why);
  };
  const live = a?.live;
  return <div className="scx-fold s2-set">
    <button type="button" className="fh" onClick={() => setOpen(!open)} aria-expanded={open}><b>Settings · {acctName(a)} {open ? '▾' : '▸'}</b>
      <span className="m">applies from the next signal · open trades keep the config they started with{live?.config_hash ? ` (#${live.id} → #${live.config_hash})` : ''} · each change makes a new config #</span></button>
    {open && a && <><div className="scx-set">{[...GROUPS, 'other'].map((gname) => {
      const rs = rows.filter((r) => r[3] === gname);
      if (!rs.length) return null;
      return <React.Fragment key={gname}><div className="g">{gname}</div>{rs.map(([k, l, kind]) => <div key={k} className={changed.includes(k) ? 'ch' : ''} title={k}><span className="k">{l}</span>
        {kind === 'bool' ? <span className="v"><Switch on={!!cur[k]} onChange={(v) => set(k, v)} /> {cur[k] ? 'ON' : 'OFF'}</span>
          : kind === 'tf' ? <span className="v"><select className="s2-sel mono" value={cur[k] ?? a.timeframe ?? ''} onChange={(e) => set(k, e.target.value)} aria-label={l}>{TFS.map((x) => <option key={x} value={x}>{x}</option>)}</select></span>
          : Array.isArray(kind) ? <span className="v"><select className="s2-sel" value={cur[k] ?? ''} onChange={(e) => set(k, e.target.value)} aria-label={l}>
            {[...new Set([...kind, ...(cur[k] != null && !kind.includes(cur[k]) ? [cur[k]] : [])])].map((x) => <option key={x} value={x}>{(k === 'alerts' ? ALERT_WORD : OPT_WORD)[x] || x}</option>)}</select></span>
          : <span className="v"><input className="btc-in" inputMode={kind === 'num' ? 'decimal' : 'text'} value={cur[k] == null ? '' : String(cur[k])} placeholder={k === 'breakeven_offset_pct' ? fx(cst.rt, 3) : ''}
            onChange={(e) => set(k, e.target.value)} aria-label={l} /></span>}</div>)}</React.Fragment>;
    })}
      <div className="g">worked out (read-only)</div>
      <div><span className="k">round trip (maker in, taker out)</span><span className="v">{pct(cst.rt, 3)}</span></div>
      <div><span className="k">min 1R</span><span className="v">{pct(cst.minR)} (costs ≤ {fx(cst.mc)}R)</span></div>
      <div><span className="k">config hash</span><span className="v">#{a.config_hash || '—'}</span></div>
    </div>
    <div className="scx-save"><button type="button" className="btn small" disabled={busy || !changed.length} onClick={go}>Save{changed.length ? ` (${changed.length})` : ''}</button>
      <button type="button" className="btn ghost small" disabled={busy} onClick={doReset}>Reset to defaults</button>
      {draft && <button type="button" className="btn ghost small" onClick={() => { setDraft(null); setMsg(''); }}>Discard</button>}
      <span className={`small ${/^Saved|^Defaults/.test(msg) ? 'muted' : 'down'}`}>{msg}</span></div></>}
  </div>;
}

const Legend = ({ E }) => <div className="scx-leg">
  <span><i style={{ background: C.ema9 }} />EMA9</span><span><i style={{ background: C.ema21 }} />EMA21</span><span><i style={{ background: C.vwap }} />VWAP ({OPT_WORD[E?.vwap_anchor] || E?.vwap_anchor || 'anchor'})</span>
  <span><i className="d" style={{ borderColor: C.sl }} />stop</span><span><i className="d" style={{ borderColor: C.target }} />partial target</span><span><i className="d" style={{ borderColor: C.be, borderTopStyle: 'dotted' }} />BE trigger / BE stop</span>
  <span><i style={{ background: C.trail }} />runner trail (stepped · only tightens)</span><span>▲▼ entry · ■ exit · ● signal</span>
  <span>trigger <span className="s2-trg A">A</span> EMA9 rejection (short) / bounce (long) · <span className="s2-trg B">B</span> 5-bar breakdown (short) / breakout (long)</span>
  <span>row: <b className="run">amber</b> open · <b className="down">red</b> loss · <b className="muted">grey</b> breakeven · <b className="up">green</b> win</span>
  <span>skip reasons: <span className="s2-rc small">1R &lt; min (cost)</span> <span className="s2-rc gate">gate</span> <span className="s2-rc lim">daily limit / margin</span> <span className="s2-rc gap">data gap</span></span>
  <span>exit reasons: partial · runner trail · stop · breakeven · max hold · owner</span><span>R = pts ÷ 1R pts · costs in R = $ ÷ (1R pts × BTC) · ₹ at the USD/INR setting</span></div>;

export default function ScalperPage({ tabs }) {
  const phone = useIsPhone();
  const [d, reload, loadErr] = useLiveOr('crypto_scalp2', api.getScalp2, 10000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [sel, setSel] = useState(null);
  const [tip, setTip] = useState(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const accts = useMemo(() => (Array.isArray(d?.accounts) ? d.accounts : []), [d]);
  const [aid, setAid] = useState(() => { try { return localStorage.getItem('bp.btc.acct') || 'A'; } catch { return 'A'; } });
  const a = accts.find((x) => x.id === aid) || accts[0] || null;
  const E = useMemo(() => a?.effective || {}, [a]);
  const tf = a?.timeframe || E.timeframe || '5m';
  const pick = (id) => { setAid(id); setSel(null); try { localStorage.setItem('bp.btc.acct', id); } catch { /* private mode */ } };
  const rows = useMemo(() => (Array.isArray(a?.trades) ? a.trades : []), [a]);
  const live = a?.live && typeof a.live === 'object' ? a.live : null;
  const chosen = (sel != null && rows.find((r) => r.id === sel)) || live || null;
  useEffect(() => { const t = setInterval(() => setNow(Date.now() / 1000), live ? 1000 : 30000); return () => clearInterval(t); }, [live]);
  // the account's candles: re-read every 15 s, on a new account / timeframe / selection
  const [raw, setRaw] = useState(undefined);
  const aId = a?.id;
  useEffect(() => {
    if (!aId) return undefined;
    let alive = true;
    setRaw(undefined);
    const get = () => api.scalp2Candles(aId, phone ? 120 : 200, sel ?? undefined).then((x) => { if (alive) setRaw(x); }).catch(() => { if (alive) setRaw((o) => (o === undefined ? null : o)); });
    get();
    const t = setInterval(get, 15000);
    return () => { alive = false; clearInterval(t); };
  }, [aId, tf, sel, phone]);
  const lastClose = useMemo(() => { const c = raw?.candles; const k = Array.isArray(c) && c.length ? c[c.length - 1] : null; return k ? N(k.close ?? k.c ?? (Array.isArray(k) ? k[4] : null)) : null; }, [raw]);
  const atr = N(raw?.atr14 ?? raw?.atr) ?? N(json(live?.gate_json).atr14);
  // the report + compare: on account / period change and once a minute
  const [period, setPeriod] = useState('7d');
  const [rep, setRep] = useState(null);
  const [repErr, setRepErr] = useState('');
  const [cmp, setCmp] = useState(undefined);
  useEffect(() => {
    if (!aId) return undefined;
    let alive = true;
    const get = () => {
      api.scalp2Report(aId, period).then((x) => { if (alive) { setRep(x); setRepErr(''); } }).catch((e) => { if (alive) { setRep(null); setRepErr(e.message); } });
      api.scalp2Compare(period).then((x) => { if (alive) setCmp(x); }).catch(() => { if (alive) setCmp(null); });
    };
    get();
    const t = setInterval(get, 60000);
    return () => { alive = false; clearInterval(t); };
  }, [aId, period]);
  const cmpRef = useRef(null);
  const done = (r) => { const v = r?.scalp2 || r; if (v && typeof v === 'object' && Array.isArray(v.accounts)) push('crypto_scalp2', v); reload(); setErr(''); };
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      done(r);
      if (r && r.ok === false) { setErr(r.why || 'not done'); return { ok: false, why: r.why }; }
      return { ok: true };
    } catch (e) { setErr(e.message); return { ok: false, why: e.message }; } finally { setBusy(false); }
  };
  const save = (values) => run(() => api.scalp2Settings({ account: a.id, values }));
  const reset = () => run(() => api.scalp2Settings({ account: a.id, reset: true }));
  const toggle = (enabled) => run(() => api.scalp2Account(a.id, enabled));
  const flat = () => {
    if (!live || !window.confirm(`Close #${live.id ?? ''} now?\n\nIt exits at the market (taker; reason: owner). PAPER: nothing is sent to Delta.`)) return;
    run(() => api.scalp2Flat(a.id));
  };
  const [full, setFull] = useState(false);
  useEffect(() => {
    if (!full) return undefined;
    const k = (e) => { if (e.key === 'Escape') setFull(false); };
    window.addEventListener('keydown', k); document.body.classList.add('btc-full-open');
    return () => { window.removeEventListener('keydown', k); document.body.classList.remove('btc-full-open'); };
  }, [full]);
  const H = a?.health || {};
  const hState = H.state || (a ? (a.enabled ? 'running' : 'off') : '—');
  const missing = !d && loadErr;
  const t = a?.today || {};
  const todayRows = useMemo(() => { const k = dayKey(Date.now() / 1000); return rows.filter((r) => dayKey(r.entry_at ?? r.signal_t) === k || isOpen(r)); }, [rows]);
  const chartTrades = sel != null && chosen && !todayRows.includes(chosen) ? [...todayRows, chosen] : todayRows;
  return <div className="rd scx s2">
    <Head title="₿ BTC" right={<><Chip dot={hState === 'running' ? 'ok' : /no data|stale|gap/.test(hState) ? 'warn' : undefined} c={/no data|stale|gap/.test(hState) ? 'warn' : ''}
      title={`candles ${H.candles_age_s ?? '—'} s old · ticker ${H.ticker_age_s ?? '—'} s old · exchange clock offset ${H.clock_offset_s ?? '—'} s`}>{hState}{H.candles_age_s != null ? ` · candle ${Math.round(H.candles_age_s)} s` : ''}{H.ticker_age_s != null && !phone ? ` · tick ${Math.round(H.ticker_age_s)} s` : ''}</Chip>
      <Chip c="warn" title="paper: fills are simulated; nothing reaches the broker">paper · no orders</Chip></>}>
      <span className="muted small">BTCUSD perpetual · Delta Exchange · IST</span></Head>
    {tabs}
    {missing && <div className="rbanner warn">The v2 scalper is not on this server yet ({loadErr}). The page fills in when GET /api/crypto/scalp2 answers; the old records are under “legacy 1m”.</div>}
    {err && <div className="rbanner bad">{err}</div>}
    {!a ? <div className="scx-none muted">{d ? 'No scalper accounts on this server yet.' : missing ? 'Nothing to show until the v2 routes answer.' : 'Loading the paper accounts…'}</div> : <>
    <Accounts list={accts} cur={a?.id} pick={pick} onCompare={() => cmpRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })} />
    <Strip key={a?.id || '-'} a={a} d={d} atr={atr} save={save} toggle={toggle} busy={busy || !a} phone={phone} />
    <h4 className="scx-h">live trade {a && <span className="m">{acctName(a)}</span>}</h4>
    {live ? <LiveCard s={live} a={a} d={d} last={lastClose} now={now} onFlat={flat} busy={busy} />
      : <div className="scx-none muted">{!a ? 'No account yet.' : a.enabled ? <>No open trade · waiting for a closed {tf} candle that passes the gate{N(t.cooldown_bars_left) ? ` · cooldown ${t.cooldown_bars_left} bars` : ''}</> : <>{acctName(a)} is off · switch it on above to trade the {tf} candles (paper)</>}</div>}
    <h4 className="scx-h">chart · {tfWord(tf)}</h4>
    <div className={`rpanel scx-cp ${full ? 'scx-full' : ''}`}>
      <div className="ph"><b>BTCUSD · {tf}</b><span className="r">{chosen && sel != null && <button type="button" className="btn ghost small" onClick={() => setSel(null)} title="back to the live trade">#{chosen.id} ✕</button>}
        <button type="button" className="btn ghost small" onClick={() => setFull(!full)}>{full ? '✕ Exit' : phone ? '⛶' : '⛶ Full screen'}</button></span></div>
      <div className="scx-tools"><span className="scx-chip">EMA9 · EMA21 · VWAP {OPT_WORD[E.vwap_anchor] || E.vwap_anchor || ''}</span><span className="scx-chip b">trade levels · {chosen ? `#${chosen.id}` : 'none'}</span><span className="scx-chip">trades today · on</span></div>
      <ScalpChart raw={raw} tf={tf} trades={chartTrades} sig={chosen} E={E} phone={phone} viewKey={`${a?.id}|${tf}|${sel ?? ''}|${full ? 'f' : ''}`} />
    </div>
    <h4 className="scx-h">trades · newest first {a && <span className="m">{acctName(a)} · R after costs is the headline</span>}</h4>
    <div className="rpanel s2-tp">{rows.length ? (phone ? <TradesStacked rows={rows} a={a} sel={sel} onSel={(id) => setSel(id === sel ? null : id)} />
      : <TradesTable rows={rows} a={a} sel={sel} onSel={(id) => setSel(id === sel ? null : id)} onTip={(r, e) => setTip(r ? { r, x: e.clientX - 120, y: e.clientY } : null)} />)
      : <p className="muted small rempty">No trades yet on this account: each one appears here when its limit order is placed, with the costs and R before / after.</p>}
      {rows.length > 0 && <div className="rnote">* open: R and ₹ after the costs paid so far, not counted in totals · R before costs is measured at the order / stop price; slippage sits in the costs · a grey config # = settings before the current ones</div>}</div>
    <CostTip tip={tip} />
    <Skipped key={`sk${a?.id}`} list={Array.isArray(a?.skips) ? a.skips : []} phone={phone} />
    <h4 className="scx-h">report</h4>
    <Report a={a} rep={rep} cmp={cmp} period={period} setPeriod={setPeriod} err={repErr} cmpRef={cmpRef} phone={phone} />
    <Settings a={a} saveVals={save} reset={reset} busy={busy || !a} />
    <Legend E={E} />
    </>}
  </div>;
}
