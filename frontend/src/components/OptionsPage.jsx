import React, { useEffect, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import AttentionStrip from './AttentionStrip';
import { NextChip } from './NextUp';
import { Switch, Seg } from './ui2';
import { AiWhy } from './AiDot';
import { GuideLink } from './PeBuyerPage';
import NrChart from './NrChart';

// 🧩 NIFTY range breakout · buy CE / PE · 3-min (paper by default; Real = Kite orders tagged bprange, on only after typing
// REAL in the confirm). The range is the previous session's NIFTY
// high / low (saved at 3:20 PM for the next trading day), editable here or in Telegram until the first entry. From 9:25 AM
// a CLOSED 3-minute candle above the range buys the CE nearest delta 0.70, below it the PE nearest −0.70 (nearest weekly,
// 1 lot, the ask). Exits: target NIFTY +70 from the entry close, stop NIFTY −35, premium stop −40, 3:10 PM, kill, Exit now.
// A second entry only after a stop and a close back inside the range. Reads GET /api/options (stream topic "options");
// the range, skip, switches, rules and Exit now go through POST /options/range(/reset), /options/skip, PUT /options/switch,
// PUT /options/rules and POST /options/exit; the day chart (NrChart.jsx) reads GET /options/chart. Every number and 12-hour
// IST label comes from the server.

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-IN'));
const f2 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const sg = (v) => (+v > 0 ? '+' : +v < 0 ? '−' : '');
const inr = (v) => (N(v) == null ? '—' : `${sg(v)}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
const tone = (v) => (N(v) == null ? '' : +v > 0 ? 'up' : +v < 0 ? 'down' : '');
const TONE = { ok: 'up', bad: 'down', warn: 'warn' };
const ModeTag = ({ m }) => <span className={`pe-tag ${m === 'real' ? 'real' : 'paper'}`}>{m === 'real' ? 'REAL' : 'PAPER'}</span>;
const WHY_BAD = new Set(['stop (NIFTY)', 'stop (premium)', 'kill', 'exit now']);
const SOURCE = { auto: 'auto', web: 'you · website', telegram: 'you · Telegram' };
// A long " · " value on two fixed lines (each cut with … and the full text on hover), so a card keeps its size whatever the numbers
const Two = ({ s, c = '' }) => {
  const t = s == null || s === '' ? '—' : String(s);
  const p = t.split(' · ');
  if (p.length < 3) return <span className={`mono ${c}`} title={t}>{t}</span>;      // the line count follows the parts, never the numbers
  const h = Math.ceil(p.length / 2);
  return <span className={`mono l2 ${c}`} title={t}><span className="ln">{p.slice(0, h).join(' · ')}</span><span className="ln">· {p.slice(h).join(' · ')}</span></span>;
};

// Today's range: the high and the low, each editable on its own until the first entry (a Telegram line follows each save)
function RangeCard({ d, busy, run }) {
  const e = d?.edit || {};
  const [hiV, setHi] = useState('');
  const [loV, setLo] = useState('');
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    if (!dirty) { setHi(N(e.high) == null ? '' : String(e.high)); setLo(N(e.low) == null ? '' : String(e.low)); }
  }, [e.high, e.low, dirty]);
  const locked = !!e.locked;
  const hiN = N(hiV), loN = N(loV);
  const width = hiN != null && loN != null ? hiN - loN : null;
  const save = async () => {
    const body = {};
    if (hiN != null && hiN !== N(e.high)) body.high = hiN;
    if (loN != null && loN !== N(e.low)) body.low = loN;
    if (!Object.keys(body).length) { setDirty(false); return; }
    if (await run(() => api.optionsRange(body))) setDirty(false);
  };
  const reset = async () => {
    if (!window.confirm(`Back to the auto range ${f0(e.auto?.low)} – ${f0(e.auto?.high)}?`)) return;
    if (await run(api.optionsRangeReset)) setDirty(false);
  };
  const skip = () => {
    const on = !e.skip;
    if (on && !window.confirm(`Skip ${e.day_label || 'today'}?\n\nNo entries that day; an open position keeps its exits.`)) return;
    run(() => api.optionsSkip(on));
  };
  const inp = (v, set, label) => <input className="pe-in or-in" inputMode="decimal" value={v} disabled={busy || locked || !d} aria-label={label}
    onChange={(ev) => { set(ev.target.value); setDirty(true); }} />;
  return <div className="rpanel pe-p">
    <div className="ph pe-gh"><b>{d?.edit_is_next ? `Range for ${e.day_label || 'the next day'}` : "Today's range"}</b>
      <span className="r">{e.day_label}{locked ? ` · locked at the first entry (${e.locked_t || ''})` : ' · editable until the first entry'}</span></div>
    <div className="pe-r"><span className="k">Set automatically</span><span className="mono">{e.auto?.label || '—'}</span></div>
    <div className="pe-r"><span className="k">Range high</span>{inp(hiV, setHi, 'range high')}</div>
    <div className="pe-r"><span className="k">Range low</span>{inp(loV, setLo, 'range low')}</div>
    <div className="pe-r"><span className="k">Width</span><span className="mono">{width == null ? '—' : `${f2(width)} pts`}</span></div>
    <div className="pe-r"><span className="k">Set by</span><span className="mono">{e.set_by || SOURCE[e.source] || '—'}</span></div>
    <div className="pe-r or-btns"><span className="k" />
      <button type="button" className="btn ghost small" disabled={busy || locked || !e.auto?.high} onClick={reset}>Reset to auto</button>
      <button type="button" className="btn small" disabled={busy || locked || !dirty} onClick={save}>Save range</button></div>
    <div className="pe-r"><span className="k">{e.skip ? `⏸ Skipped (${e.skip.by === 'telegram' ? 'Telegram' : 'website'} ${e.skip.t || ''})` : 'No entries this day'}</span>
      <button type="button" className="btn ghost small" disabled={busy || !d} onClick={skip}>{e.skip ? 'Undo skip' : 'Skip this day'}</button></div>
    {e.gap ? <GapBlock g={e.gap} locked={locked} busy={busy} run={run} /> : null}
    {d?.edit_is_next && d?.range?.high ? <div className="rnote">After 3:20 PM edits are for {e.day_label}; today ({d.range.day_label}) ran on {f0(d.range.low)} – {f0(d.range.high)}.</div> : null}
    <div className="rnote or-hist">{(e.history || []).length ? e.history.slice(-5).map((h, i) => <span key={i}>{h}</span>)
      : 'Edit here or in Telegram (⬆️ Edit high · ⬇️ Edit low, or type “high 25760”); the last save wins.'}</div>
  </div>;
}

// 🧭 A gap day: how far NIFTY opened past the saved range, where each side of the moved range came from, the saved
// range struck through, and ↩ Keep saved range / ✅ Use it (Ask me on) until the first entry
function GapBlock({ g, locked, busy, run }) {
  const up = N(g.gap) > 0;
  const keep = () => window.confirm(`Keep the saved range ${f0(g.saved?.low)} – ${f0(g.saved?.high)} today?`) && run(api.optionsGapKeep);
  const head = g.keep ? `gap range undone · ${g.keep.by === 'no answer' ? 'no answer' : g.keep.by === 'telegram' ? 'Telegram' : 'website'} ${g.keep.t || ''}`
    : g.move ? `GAP ${up ? 'UP +' : 'DOWN '}${f0(g.gap)} · ${g.stage} ${g.t || ''}` : `no gap move · ${g.stage} ${g.t || ''}`;
  return <div className="or-gap">
    <div className="pe-r"><span className="k">🧭 Gap range</span><b className={g.keep ? 'muted' : 'warn'}>{head}</b></div>
    {g.move && !g.keep ? <>
      <div className="pe-r"><span className="k">Top (CE above)</span><span className="mono or-src">{g.src?.high || '—'}</span></div>
      <div className="pe-r"><span className="k">Bottom (PE below)</span><span className="mono or-src">{g.src?.low || '—'}</span></div>
      <div className="pe-r"><span className="k">Saved range</span><s className="mono muted">{f0(g.saved?.low)} – {f0(g.saved?.high)}</s></div>
      <div className="pe-r"><span className="k">First entry</span><span className="mono">from {g.entry_from}{g.ask ? (g.ok ? ' · OK’d' : ' · waits for your OK') : ''}</span></div>
      <div className="pe-r or-btns"><span className="k" />
        <button type="button" className="btn ghost small" disabled={busy || locked} onClick={keep}>↩ Keep saved range</button>
        {g.ask && !g.ok ? <button type="button" className="btn small" disabled={busy || locked} onClick={() => run(api.optionsGapOk)}>✅ Use it</button> : null}</div>
    </> : <div className="rnote">{g.why}</div>}
    {g.pre_note ? <div className="rnote">{g.pre_note}</div> : null}
  </div>;
}

function Check({ d }) {
  return <div className="rpanel pe-p">
    <div className="ph"><b>Today's check</b><span className="r">{d?.status === 'open' ? 'position open' : d?.status || ''}</span></div>
    {(d?.check || []).map((x) => <div className="pe-r v" key={x.key}><span className="k">{x.label}</span><Two s={x.value} c={TONE[x.tone] || ''} /></div>)}
    {(d?.log || []).length ? <details className="or-log"><summary className="muted small">today's log · {d.log.length}</summary>
      <div className="rnote pe-sllog">{d.log.map((x, i) => <span key={i}>{x.t} · {x.text}</span>)}</div></details> : null}
  </div>;
}

function Switches({ d, busy, run, onReal }) {
  const sw = d?.switches || {};
  const k = d?.kite || {};
  const [lots, setLots] = useState('');
  const [cap, setCap] = useState('');
  const [dirty, setDirty] = useState(false);
  useEffect(() => { if (!dirty) { setLots(N(sw.kite_lots_max) == null ? '' : String(sw.kite_lots_max)); setCap(N(sw.day_loss_cap) == null ? '' : String(sw.day_loss_cap)); } },
    [sw.kite_lots_max, sw.day_loss_cap, dirty]);
  const set = (name, on) => {
    if (name === 'real' && on) { onReal(); return; }
    if (name === 'kill' && on && !window.confirm(`Kill switch: ${sw.real ? 'cancel the Kite orders, sell the open option at MARKET' : 'close the open position now'} (if any) and block new entries until it is turned off?`)) return;
    run(() => api.optionsSwitch(name, on));
  };
  const save = async () => { if (await run(() => api.optionsRules({ values: { kite_lots_max: lots, day_loss_cap: cap } }))) setDirty(false); };
  const inp = (v, setV, label) => <input className="pe-in" inputMode="decimal" value={v} disabled={busy || !d} aria-label={label}
    onChange={(e) => { setV(e.target.value); setDirty(true); }} />;
  return <div className="rpanel pe-p">
    <div className="ph"><b>Switches</b><span className="r">this strategy only</span></div>
    <div className="pe-r"><Switch on={!!sw.enabled} disabled={busy || !d} onChange={(x) => set('enabled', x)} /><b>Enabled</b><span className="k">watches from {d?.watch_label || '—'}</span></div>
    <div className="pe-r"><Switch on={!!sw.paper} disabled={busy || !d} onChange={(x) => set('paper', x)} /><b>Paper</b><span className="k">default · fills at the ask / bid{sw.real ? ' · Real is on: new entries go to Kite' : ''}</span></div>
    <div className="pe-r"><Switch red on={!!sw.real} disabled={busy || !d || (!sw.real && !k.login)} onChange={(x) => set('real', x)}
      title={k.login ? 'real orders on Kite · type REAL to confirm' : 'log in to Kite first'} /><b>Real (Kite)</b>
      <span className={`k ${k.login ? 'up' : 'warn'}`}>{k.login ? 'logged in ✓' : 'logged out · no new Kite entries'}</span></div>
    <div className="pe-r"><Switch on={!!sw.telegram} disabled={busy || !d} onChange={(x) => set('telegram', x)} /><b>Telegram</b><span className="k">range · entries · exits · every Kite order</span></div>
    <div className="pe-r"><Switch red on={!!sw.kill} disabled={busy || !d} onChange={(x) => set('kill', x)} /><b>Kill switch</b><span className="k">cancels Kite orders + exits at market · no new entries</span></div>
    <div className="pe-r"><span className="k">Max lots on Kite</span>{inp(lots, setLots, 'max lots on Kite')}</div>
    <div className="pe-r"><span className="k">Day loss cap (₹, 0 = off) · stops new real entries</span>{inp(cap, setCap, 'day loss cap')}</div>
    {dirty && <div className="pe-r"><span className="k">not saved yet</span><button type="button" className="btn small" disabled={busy} onClick={save}>Save</button></div>}
    <div className="rnote">Real on: every entry goes to Kite automatically (MARKET buy, {k.product || 'MIS'}, tag bprange, then an SL on Kite). Off again → the open position keeps its Kite stop; no new Kite entries.</div>
  </div>;
}

// The confirm before Real goes on: what it will do, and the typed word REAL
function RealConfirm({ d, busy, run, onClose }) {
  const [word, setWord] = useState('');
  const r = d?.rules || {}, k = d?.kite || {};
  const go = async () => { if (await run(() => api.optionsSwitch('real', true, word.trim()))) onClose(); };
  return <div className="rpanel pe-p or-real">
    <div className="ph"><b>⚠ Turn on Real (Kite)?</b></div>
    <div className="or-realb">
      <p>From the next signal, this strategy will place <b>real orders with real money</b> on your Kite account:</p>
      <ul>
        <li>Entry: BUY {k.lots ?? 1} lot{(k.lots ?? 1) === 1 ? '' : 's'} at MARKET (market protection) on the CE / PE it picks</li>
        <li>Stop on Kite at once: SL at the premium stop (fill − {r.prem_stop_pts ?? 40})</li>
        <li>NIFTY stop, NIFTY target, {d?.time_exit_label || '3:10 PM'} time exit: the app cancels the stop and sells at MARKET</li>
        <li>Product {k.product || 'MIS'} · tag bprange · only these orders are read</li>
      </ul>
      <div className="or-realc"><label>Type <b>REAL</b> to confirm: <input className="pe-in or-word" value={word} onChange={(e) => setWord(e.target.value)} aria-label="type REAL" /></label>
        <button type="button" className="btn danger small" disabled={busy || word.trim() !== 'REAL'} onClick={go}>Turn on Real</button>
        <button type="button" className="btn ghost small" onClick={onClose}>Cancel</button></div>
    </div>
  </div>;
}

// What happens when a Kite step fails (shown while Real is on)
const FAILS = [['Entry refused', 'no trade · red line + Telegram with Kite\'s reason', ''], ['SL refused', '"No stop on Kite · app watching" · Telegram · app sells at the stop', 'down'],
  ['Exit refused', 'SL re-placed · Telegram "exit by hand" · Exit now tries again', 'down'], ['Kite logged out', 'no new entries · open stop stays on Kite', '']];
const Fails = () => <div className="rpanel pe-p"><div className="ph"><b>If something fails</b><span className="r">Real (Kite)</span></div>
  {FAILS.map(([a, b, c]) => <div className="pe-r v" key={a}><span className="k">{a}</span><Two s={b} c={c} /></div>)}</div>;

function Position({ p, busy, onExit }) {
  const b = p.bar || {};
  const kt = p.kite;
  const tick = (v, col, h = 14) => (N(v) == null ? null : <i style={{ left: `${v}%`, background: col, height: h }} />);
  return <div className="rpanel pe-p">
    <div className="ph pe-gh"><b>Open position · <ModeTag m={p.mode} /></b><span className="r">entry {p.n} · {p.side} · entered {p.entered}</span></div>
    <div className="gd-two">
      <div>
        <div className="pe-r v"><span className="k">Option</span><Two s={p.option} /></div>
        <div className="pe-r v"><span className="k">Now</span><span className="mono l2"><span className="ln">{p.now}</span><span className="ln"><b className={tone(p.pnl)}>{inr(p.pnl)}</b> before exit charges</span></span></div>
        <div className="pe-r v"><span className="k">Target (NIFTY)</span><Two s={p.target} c="up" /></div>
      </div>
      <div>
        <div className="pe-r v"><span className="k">Stop (NIFTY)</span><Two s={p.stop} c="down" /></div>
        <div className="pe-r v"><span className="k">Stop (premium)</span><Two s={p.prem_stop} c="down" /></div>
        <div className="pe-r v"><span className="k">Which stop is nearer</span><Two s={p.nearer} /></div>
      </div>
    </div>
    {kt && <div className="pe-r v"><span className="k">Kite orders</span><span className="mono l2 or-orders">{(kt.orders || []).length ? kt.orders.map((o, i) => (
      <span className="ln" key={i} title={o.note || ''}>{o.text} <b className={TONE[o.tone] || ''}>{o.status}</b></span>)) : <span className="ln">—</span>}</span></div>}
    {kt && (kt.note || !kt.sl_ok) && <div className="rbanner bad">{kt.note || kt.sl}{kt.exiting ? ` · sell sent ${kt.exiting}` : ''}</div>}
    <div className="pe-bar" title={b.label}>{tick(b.stop, 'var(--bad)')}{tick(b.entry, 'var(--warn)')}{tick(b.now, 'var(--text)', 18)}{tick(b.target, 'var(--ok)')}</div>
    <div className="pe-r pe-note"><span className="k"><Two s={`bar: ${b.label || '—'} · time exit ${p.time_exit}`} /></span>
      <button type="button" className="btn danger small" disabled={busy} onClick={onExit}>{p.mode === 'real' ? 'Exit now… (Kite MARKET)' : 'Exit now…'}</button></div>
  </div>;
}

const RULE_HINT = 'edit here · Save · applies from the next entry';

const GAP_LV = [['gap_lv_days', 'Levels · day highs / lows'], ['gap_lv_swings', 'Levels · 15-min swings'], ['gap_lv_close', "Levels · yesterday's close"],
  ['gap_lv_pivots', 'Levels · pivots R1 R2 S1 S2'], ['gap_lv_round', 'Levels · round 100s']];

function Rules({ d, busy, run }) {
  const saved = d?.rules;
  const [v, setV] = useState(saved || {});
  const [dirty, setDirty] = useState(false);
  useEffect(() => { if (saved && !dirty) setV(saved); }, [saved, dirty]);
  const set = (k, x) => { setV((o) => ({ ...o, [k]: x })); setDirty(true); };
  const inp = (k) => <input className="pe-in" value={v[k] ?? ''} disabled={busy || !d} onChange={(e) => set(k, e.target.value)} aria-label={k} />;
  const days = Array.isArray(v.days) ? v.days : [];
  const save = async () => { if (await run(() => api.optionsRules({ values: v }))) setDirty(false); };
  const reset = async () => { if (window.confirm('Reset every NIFTY range breakout rule to its default?') && await run(() => api.optionsRules({ reset: true }))) setDirty(false); };
  return <div className="pe-grid">
    <div className="rpanel pe-p">
      <div className="ph"><b>Range</b><span className="r">{RULE_HINT}</span></div>
      <div className="pe-r"><span className="k">Auto-set time (next day's range)</span>{inp('range_at')}</div>
      <div className="pe-r"><span className="k">Auto range from</span><span className="mono">day high / low</span></div>
      <div className="pe-r"><span className="k">Range edit allowed until</span><span className="mono">first entry of the day</span></div>
      <div className="pe-r"><span className="k">Telegram range alert</span>{inp('alert_at')}</div>
      <div className="pe-r"><span className="k">Sanity · within % of NIFTY</span>{inp('sanity_pct')}</div>
    </div>
    <div className="rpanel pe-p">
      <div className="ph"><b>Entry</b><span className="r">closes only · wicks don't count</span></div>
      <div className="pe-r"><span className="k">Watch from</span>{inp('watch_from')}</div>
      <div className="pe-r"><span className="k">Candle (min)</span>
        <select className="pe-in" value={v.candle_min ?? 3} disabled={busy || !d} onChange={(e) => set('candle_min', +e.target.value)} aria-label="candle_min">
          {[1, 3, 5, 15].map((m) => <option key={m} value={m}>{m} min</option>)}</select></div>
      <div className="pe-r"><span className="k">Last new entry</span>{inp('last_entry')}</div>
      <div className="pe-r"><span className="k">Option delta (≈ ITM)</span>{inp('delta')}</div>
      <div className="pe-r"><span className="k">Expiry</span>
        <select className="pe-in" value={v.expiry || 'near'} disabled={busy || !d} onChange={(e) => set('expiry', e.target.value)} aria-label="expiry">
          <option value="near">nearest weekly</option><option value="next">next weekly</option></select></div>
      <div className="pe-r"><span className="k">Lots</span>{inp('lots')}</div>
      <div className="pe-r"><span className="k">Entries a day</span>{inp('entries_day')}</div>
    </div>
    <div className="rpanel pe-p">
      <div className="ph"><b>Exit</b><span className="r">first one hit wins</span></div>
      <div className="pe-r"><span className="k">Stop · NIFTY points</span>{inp('stop_pts')}</div>
      <div className="pe-r"><span className="k">Stop · premium points</span>{inp('prem_stop_pts')}</div>
      <div className="pe-r"><span className="k">Target · NIFTY points</span>{inp('target_pts')}</div>
      <div className="pe-r"><span className="k">Time exit</span>{inp('time_exit')}</div>
      <div className="pe-r pe-days"><span className="k">Trading days</span><span className="pe-dsw">{(d?.days || []).map((n, i) => (
        <span key={n}><Switch on={!!days[i]} disabled={busy || !d} onChange={(x) => set('days', days.map((y, j) => (j === i ? x : y)))} title={n} /><small>{n}</small></span>))}</span></div>
      <div className="pe-r"><span className="k">{dirty ? 'not saved yet' : ''}</span>
        <button type="button" className="btn ghost small" disabled={busy || !d} onClick={reset}>Reset</button>
        <button type="button" className="btn small" disabled={busy || !dirty} onClick={save}>Save</button></div>
    </div>
    <div className="rpanel pe-p">
      <div className="ph"><b>🧭 Gap range</b><span className="r">NIFTY opens past the range → it moves that way</span></div>
      <div className="pe-r"><span className="k">Move the range on a gap</span>
        <select className="pe-in" value={v.gap_mode || 'levels'} disabled={busy || !d} onChange={(e) => set('gap_mode', e.target.value)} aria-label="gap_mode">
          <option value="off">off</option><option value="levels">levels</option><option value="first5">5 min</option></select></div>
      <div className="pe-r"><span className="k">Minimum gap · points</span>{inp('gap_min_pts')}</div>
      <div className="pe-r"><span className="k">Nearest level at least · points</span>{inp('gap_level_min')}</div>
      <div className="pe-r"><span className="k">Max distance from the open · points</span>{inp('gap_level_max')}</div>
      <div className="pe-r"><span className="k">Fallback · open ± points</span>{inp('gap_fallback_pts')}</div>
      <div className="pe-r"><span className="k">Min width · points</span>{inp('gap_width_min')}</div>
      <div className="pe-r"><span className="k">Max width · points</span>{inp('gap_width_max')}</div>
      <div className="pe-r"><span className="k">Look back · sessions</span>{inp('gap_lookback')}</div>
      {GAP_LV.map(([k, n]) => <div className="pe-r" key={k}><span className="k">{n}</span><Switch on={!!v[k]} disabled={busy || !d} onChange={(x) => set(k, x)} title={n} /></div>)}
      <div className="pe-r"><span className="k">Proposal at the pre-open (9:08)</span><Switch on={!!v.gap_preopen} disabled={busy || !d} onChange={(x) => set('gap_preopen', x)} title="pre-open" /></div>
      <div className="pe-r"><span className="k">Range final at</span>{inp('gap_final_at')}</div>
      <div className="pe-r"><span className="k">Gap-day first entry from</span>{inp('gap_entry_from')}</div>
      <div className="pe-r"><span className="k">Ask me before using a moved range</span><Switch on={!!v.gap_ask} disabled={busy || !d} onChange={(x) => set('gap_ask', x)} title="ask" /></div>
      <div className="pe-r"><span className="k">{dirty ? 'not saved yet' : 'your edits are never moved'}</span>
        <button type="button" className="btn small" disabled={busy || !dirty} onClick={save}>Save</button></div>
    </div>
  </div>;
}

const TOT_COLS = [['trades', 'Trades'], ['won', 'Won'], ['lost', 'Lost'], ['win_pct', 'Win %'], ['net', 'Net ₹'], ['best', 'Best'], ['worst', 'Worst'],
  ['targets', 'Targets'], ['stops', 'Stops'], ['no_trade_days', 'No-trade days']];
const totCell = (k, v) => (k === 'win_pct' ? (N(v) == null ? '—' : `${f0(v)} %`) : ['net', 'best', 'worst'].includes(k) ? <span className={tone(v)}>{inr(v)}</span> : f0(v));

function Book() {
  const [mode, setMode] = useState(() => { try { return localStorage.getItem('bp.or.mode') || 'all'; } catch { return 'all'; } });
  const [days, setDays] = useState(30);
  const [tr, setTr] = useState(null);
  useEffect(() => {
    let alive = true;
    const get = () => api.optionsTrades(mode, days).then((x) => { if (alive) setTr(x); }).catch(() => { if (alive) setTr((o) => o || { rows: [], totals: {} }); });
    get();
    const t = setInterval(get, 30000);
    return () => { alive = false; clearInterval(t); };
  }, [mode, days]);
  const pick = (m) => { setMode(m); try { localStorage.setItem('bp.or.mode', m); } catch { /* private mode */ } };
  const rows = tr?.rows || [];
  const T = tr?.totals || {};
  let prev = null;
  return <>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Results</b><span className="r"><Seg small opts={[[7, '7 d'], [30, '30 d'], [90, '90 d'], [365, '1 y']]} v={days} set={setDays} /></span></div>
      <div className="pe-scroll"><table className="pe-t pe-tot"><thead><tr><th>Mode · {days} d</th>{TOT_COLS.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
        <tbody>{['all', 'paper', 'real'].map((m) => <tr key={m} className={m === mode ? 'on' : ''} onClick={() => pick(m)}>
          <td>{m === 'all' ? <b>All</b> : <ModeTag m={m} />}</td>{TOT_COLS.map(([k]) => <td key={k}>{totCell(k, T[m]?.[k])}</td>)}</tr>)}</tbody></table></div>
    </div>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Trades</b><span className="r"><span className="muted small">one row per entry</span>
        <Seg small opts={[['all', 'all'], ['paper', 'paper'], ['real', 'real']]} v={mode} set={pick} />
        <a className="btn ghost small" href={api.optionsExportUrl(mode, days)}>CSV ⬇</a></span></div>
      <div className="pe-scroll"><table className="pe-t">
        <thead><tr><th>Day</th><th>Mode</th><th>#</th><th>Side</th><th>Option</th><th>Range</th><th>Entry (IST)</th><th>NIFTY in</th><th>Prem in</th>
          <th>Exit</th><th>Why</th><th>Prem out</th><th>Charges</th><th>P&amp;L ₹</th></tr></thead>
        <tbody>{rows.length ? rows.flatMap((r, i) => {
          const grp = r.day !== prev ? 'ss-grp' : '';
          prev = r.day;
          if (r.kind !== 'trade') return [<tr key={`d${r.day}`} className={grp}><td>{r.day_label}</td><td className="muted">—</td><td colSpan={12} className="pe-nt">{r.reason} · no trade</td></tr>];
          const out = [<tr key={r.id ?? i} className={grp}>
            <td>{r.day_label}</td><td><ModeTag m={r.mode} /></td><td>{r.n}</td><td>{r.side}</td><td>{r.option}</td><td>{r.range}</td><td>{r.entry_label}</td>
            <td>{f0(r.nifty_in)}</td><td>{f2(r.prem_in)}</td><td>{r.exit_label || '—'}</td>
            <td>{r.why ? <span className={`pe-why ${WHY_BAD.has(r.why) ? 'bad' : ''}`}>{r.why}</span> : <span className="warn">open</span>}</td>
            <td>{f2(r.prem_out)}</td><td>{N(r.charges) == null ? '—' : f0(r.charges)}</td>
            <td className={tone(r.net ?? r.open_pnl)}>{N(r.net) != null ? inr(r.net)
              : N(r.open_pnl) != null ? <span className="ss-live" title="live, before charges">open · {inr(r.open_pnl)}</span> : '—'}</td></tr>];
          if (r.ai_why) out.push(<tr key={`${r.id}-why`}><td colSpan={14} className="pe-nt"><AiWhy why={r.ai_why} /></td></tr>);
          return out;
        }) : <tr><td colSpan={14} className="pe-nt">No entries or no-trade days in the last {days} days.</td></tr>}</tbody></table></div>
      <div className="rnote">P&amp;L after charges (brokerage, STT, exchange, GST, stamp) · a no-trade day is its own row · paper fills at the ask in, the bid out · real at Kite's average prices</div>
    </div>
  </>;
}

export default function OptionsPage() {
  const [d, reload, loadErr] = useLiveOr('options', api.getOptions, 15000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      if (r && r.switches) push('options', r);
      reload(); setErr('');
      return true;
    } catch (e) { setErr(e.message); return false; } finally { setBusy(false); }
  };
  const sw = d?.switches || {};
  const rg = d?.range || {};
  const realPos = d?.position?.mode === 'real';
  const exitNow = () => { if (window.confirm(realPos ? 'Exit now on Kite?\n\nCancels the stop on Kite and sells the option at MARKET (real money).' : 'Exit now?\n\nSells the open option at the bid (paper).')) run(api.optionsExit); };
  const k = d?.kite || {};
  return <div className="rd pe or">
    <AttentionStrip tab="options" />
    <div className="or-top"><h1 className="pe-h1">📦 NIFTY range breakout · buy CE / PE · {d?.rules?.candle_min || 3}-min <GuideLink id="guide-options" /></h1><NextChip /></div>
    <div className="pe-chips">
      <span className="rchip"><ModeTag m={d?.mode} />{sw.real ? ` · Kite ${k.login ? 'on' : 'logged out'} · ${k.lots ?? 1} lot${(k.lots ?? 1) === 1 ? '' : 's'}` : ' · real off'}</span>
      <span className="rchip">NIFTY <b className="mono">{f2(d?.nifty)}</b></span>
      <span className="rchip">range <b className="mono">{f0(rg.low)} – {f0(rg.high)}</b>{N(rg.width) != null ? ` · ${f0(rg.width)} pts` : ''}</span>
      <span className="rchip">entries today <b>{d?.entries ?? 0} of {d?.entries_max ?? 2}</b></span>
      <span className="rchip">watch from <b>{d?.watch_label || '—'}</b> · {d?.rules?.candle_min || 3}-min closes</span>
      <span className="rchip">time exit <b>{d?.time_exit_label || '—'}</b></span>
    </div>
    {!d && loadErr && <div className="rbanner warn">The NIFTY range breakout is not on this server yet ({loadErr}).</div>}
    {err && <div className="rbanner bad">{err}</div>}
    {d && !d.trading_day && <div className="rbanner warn">Market closed today · showing {d.day_label}.</div>}
    <div className="pe-grid">
      <RangeCard d={d} busy={busy} run={run} />
      <Check d={d} />
      <Switches d={d} busy={busy} run={run} onReal={() => setAsking(true)} />
      {asking && <RealConfirm d={d} busy={busy} run={run} onClose={() => setAsking(false)} />}
    </div>
    {d?.position ? <Position p={d.position} busy={busy} onExit={exitNow} />
      : <div className="rpanel pe-p"><div className="ph pe-gh"><b>Open position</b><span className="r">none</span></div>
        <p className="muted small rempty">{d?.no_trade ? `No trade today · ${d.no_trade}.` : sw.enabled ? `Nothing open · a ${d?.rules?.candle_min || 3}-min close outside ${f0(rg.low)} – ${f0(rg.high)} buys the option (until ${d?.last_entry_label || '2:30 PM'}).`
          : 'Switched off · turn Enabled on to trade the range.'}</p></div>}
    <div className="rpanel pe-p">
      <div className="ph"><b>Day chart</b><span className="r">NIFTY {d?.rules?.candle_min || 3}-min · closed only · the option after the entry · IST</span></div>
      <NrChart rev={d?.chart_rev || ''} />
    </div>
    {(sw.real || realPos) && <Fails />}
    <h2 className="or-h2">Configuration <span className="muted small">all on this tab · Save applies from the next entry</span></h2>
    <Rules d={d} busy={busy} run={run} />
    <Book />
  </div>;
}
