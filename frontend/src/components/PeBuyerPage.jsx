import React, { useEffect, useMemo, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import { Switch, Seg } from './ui2';

// ₿ BTC · PE buyer: one ITM put a day on Delta Exchange India, bought in the check window only while BTC is under the fast
// and slow EMAs. Reads GET /api/crypto/pebuy/state (stream topic "crypto_pebuy", a 5 s re-read when the stream is quiet)
// and /pebuy/trades (the mode / period filter, the totals per mode); the switches, the rules, "Exit now…" and "Kill" go
// through PUT /pebuy/switch, PUT /pebuy/rules, POST /pebuy/exit and POST /pebuy/kill. Every number comes from the server;
// the page only formats (12-hour IST labels are the server's).

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-US'));
const f1 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const sg = (v) => (+v > 0 ? '+' : +v < 0 ? '−' : '');
const usd = (v, sign = false, dp = 0) => (N(v) == null ? '—' : `${sign ? sg(v) : +v < 0 ? '−' : ''}$${Math.abs(+v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })}`);
const inr = (v, sign = true) => (N(v) == null ? '—' : `${sign ? sg(v) : ''}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
const dl = (v) => (N(v) == null ? '—' : `${+v < 0 ? '−' : ''}${Math.abs(+v).toFixed(2)}`);
const tone = (v) => (N(v) == null ? '' : +v > 0 ? 'up' : +v < 0 ? 'down' : '');
const Tick = ({ ok }) => (ok === true ? <b className="up">✓</b> : ok === false ? <b className="down">✗</b> : <b className="warn">…</b>);
const ModeTag = ({ m }) => <span className={`pe-tag ${m === 'real' ? 'real' : 'paper'}`}>{m === 'real' ? 'REAL' : 'PAPER'}</span>;
const WHY_BAD = new Set(['stop', 'time', 'max loss', 'kill', 'exit now', 'expiry']);

const RULE_ROWS = [
  ['ema_fast', 'EMA length · fast TF'], ['ema_slow', 'EMA length · slow TF'], ['target_delta', 'Target put delta'], ['expiry', 'Expiry'],
  ['size', 'Size (contracts · 1000 = 1 BTC)'], ['target_pct', 'Target · option up', '%'], ['stop_pct', 'Stop · option down', '%'],
  ['max_loss_usd', 'Max loss · actual $ on the position', '$'], ['time_exit', 'Time exit (IST, next day)'],
];

function Rules({ d, busy, save, reset }) {
  const saved = d?.rules;
  const [v, setV] = useState(saved || {});
  const [dirty, setDirty] = useState(false);
  useEffect(() => { if (saved && !dirty) setV(saved); }, [saved, dirty]);
  const set = (k, x) => { setV((o) => ({ ...o, [k]: x })); setDirty(true); };
  const inp = (k, w) => <input className="pe-in" style={w ? { width: w } : undefined} value={v[k] ?? ''} onChange={(e) => set(k, e.target.value)} aria-label={k} />;
  const tfs = d?.timeframes || ['5m', '1h'];
  const sel = (k, opts) => <select className="pe-in" value={v[k] ?? ''} onChange={(e) => set(k, e.target.value)} aria-label={k}>{opts.map(([o, l]) => <option key={o} value={o}>{l}</option>)}</select>;
  const days = Array.isArray(v.days) ? v.days : [];
  const go = async () => { if (await save(v)) setDirty(false); };
  const back = async () => { if (window.confirm('Reset every PE buyer rule to its default?') && await reset()) setDirty(false); };
  return <div className="rpanel pe-p">
    <div className="ph"><b>Rules</b><span className="r">edit here · saved on Save · used from the next check</span></div>
    <div className="pe-r"><span className="k">Check window (IST)</span>{inp('win_start')}<span className="muted">–</span>{inp('win_end')}</div>
    {RULE_ROWS.map(([k, l, u]) => <div className="pe-r" key={k}><span className="k">{l}</span>
      {k === 'ema_fast' || k === 'ema_slow' ? <>{inp(`${k}_len`)}{sel(`${k}_tf`, tfs.map((x) => [x, x]))}</>
        : k === 'expiry' ? sel('expiry', Object.entries(d?.expiries || { next_daily: 'next daily (5:30 PM)' }))
          : u === '$' ? <>$ {inp(k)}</> : u === '%' ? <>{inp(k)} %</> : inp(k)}</div>)}
    <div className="pe-r pe-days"><span className="k">Trading days (off = no entry)</span><span className="pe-dsw">{(d?.days || []).map((n, i) => (
      <span key={n}><Switch on={!!days[i]} onChange={(x) => set('days', days.map((y, j) => (j === i ? x : y)))} title={n} /><small>{n}</small></span>))}</span></div>
    <div className="pe-r"><span className="k">Trades a day · open at once</span>{inp('max_trades_day')}{inp('max_open')}</div>
    <div className="pe-r"><span className="k">USD → ₹</span>{inp('usd_inr')}</div>
    <div className="pe-r"><span className="k">Capital ($)</span>{inp('capital_usd')}
      <button type="button" className="btn small" disabled={busy || !dirty} onClick={go}>Save</button>
      <button type="button" className="btn ghost small" disabled={busy} onClick={back}>Reset</button></div>
  </div>;
}

// 📘 the tab's link to its block in Strategies › All strategies (StrategyGuide.jsx): the hash opens that block and scrolls to it
export const GuideLink = ({ id }) => <a className="pe-guide" href={`#/strategies/strategies/${id}`}>📘 How it works</a>;

// A labelled price bar (PE buyer + Strangle seller cards): each mark a tick with its label ("stop $210"); the segment between
// the price in and now is green while the leg is in profit, red otherwise. Labels are stacked on rows above / below the bar
// so none overlap (a label is ~22 % wide: anchored left near the left edge, right near the right edge, centred otherwise).
const LW = 22;
export function LegBar({ marks, seg, good, title }) {
  const xs = marks.filter((m) => N(m.v) != null);
  if (!xs.length) return null;
  const hi = Math.max(...xs.map((m) => +m.v)) * 1.05 || 1;
  const pos = (v) => Math.max(0, Math.min(100, (+v / hi) * 100));
  const rows = { a0: [], a1: [], b0: [], b1: [] };
  const placed = xs.map((m) => {
    const x = pos(m.v);
    const anchor = x < 12 ? 'l' : x > 88 ? 'r' : 'c';
    const span = anchor === 'l' ? [x, x + LW] : anchor === 'r' ? [x - LW, x] : [x - LW / 2, x + LW / 2];
    const row = (m.rows || ['b0', 'a0', 'b1', 'a1']).find((r) => rows[r].every(([a, b]) => span[1] <= a || span[0] >= b)) || 'b1';
    rows[row].push(span);
    return { ...m, x, anchor, row };
  });
  const up = rows.a1.length ? 2 : rows.a0.length ? 1 : 0;
  const down = rows.b1.length ? 2 : 1;
  const base = up * 13;
  const top = (r) => (r === 'a1' ? 0 : r === 'a0' ? (up - 1) * 13 : r === 'b0' ? base + 22 : base + 35);
  const sx = seg && N(seg[0]) != null && N(seg[1]) != null ? [pos(Math.min(seg[0], seg[1])), pos(Math.max(seg[0], seg[1]))] : null;
  return <div className="pe-lbar" title={title} style={{ height: base + 22 + down * 13 }}>
    <div className="t" style={{ top: base + 8 }} />
    {sx && <div className="g" style={{ top: base + 8, left: `${sx[0]}%`, width: `${sx[1] - sx[0]}%`, background: good ? 'var(--ok)' : 'var(--bad)' }} />}
    {placed.map((m) => <React.Fragment key={m.k}><i style={{ left: `${m.x}%`, top: base + 3, background: m.c }} />
      <em style={{ left: `${m.x}%`, top: top(m.row), transform: m.anchor === 'l' ? 'none' : m.anchor === 'r' ? 'translateX(-100%)' : 'translateX(-50%)' }}>{m.l}</em></React.Fragment>)}
  </div>;
}

// The SL-on-Delta strip of a REAL card (PE buyer + Strangle seller): the mode chip, the SL now, an editable SL + "Update on
// Delta" (PUT …/sl; a rejected move keeps the old SL and shows Delta's reason in red), the last log lines.
export function SlBox({ p, onSave, busy }) {
  const [v, setV] = useState('');
  const [msg, setMsg] = useState(null);
  if (!p?.sl_editable) return null;
  const cur = N(p.delta_sl) ?? N(p.stop_px);
  const watch = p.sl_mode === 'app_watch';
  const go = async () => {
    const x = Number(v);
    if (!(x > 0)) { setMsg({ bad: true, t: 'enter the new SL price' }); return; }
    try {
      const r = await onSave(x);
      if (r?.ok) { setMsg({ bad: false, t: `SL ${usd(cur, false, 2)} → ${usd(r.sl, false, 2)} (${watch ? 'app' : 'Delta ✓'})` }); setV(''); }
      else setMsg({ bad: true, t: `Delta rejected: ${r?.reason || 'unknown'} · SL stays ${usd(r?.sl ?? cur, false, 2)}` });
    } catch (e) { setMsg({ bad: true, t: e.message }); }
  };
  const log = Array.isArray(p.sl_log) ? p.sl_log.slice(-3) : [];
  return <div className="pe-sl">
    <div className="pe-r"><span className={`pe-chip ${watch ? 'bad' : ''}`}>{p.sl_chip}</span><span className="k">SL now <span className="mono">{usd(cur, false, 2)}</span></span>
      <input className="pe-in" inputMode="decimal" value={v} placeholder={cur == null ? '' : String(cur)} onChange={(e) => setV(e.target.value)} aria-label="new SL" />
      <button type="button" className="btn small" disabled={busy || !v} onClick={go}>{watch ? 'Update SL' : 'Update on Delta'}</button></div>
    {msg && <div className={`rnote ${msg.bad ? 'down' : 'up'}`}>{msg.t}</div>}
    {log.length ? <div className="rnote pe-sllog">{log.map((x, i) => <span key={i}>{x.label} · {x.text}</span>)}</div> : null}
  </div>;
}

function Position({ p, busy, onExit, onSl }) {
  const prem = N(p.premium_usd);
  return <div className="rpanel pe-p">
    <div className="ph pe-gh"><b>Open position · {p.mode === 'real' ? 'real' : 'paper'}</b><span className="r">{p.symbol} · {f0(p.strike)} P · exp {p.expiry_label} <GuideLink id="guide-pebuy" /></span></div>
    {p.exit_error && <div className="rbanner bad">Exit failed on Delta: {p.exit_error} · the put is still open · press “Exit now…” to try again</div>}
    {p.sl_alert && <div className="rbanner bad">{p.sl_alert}</div>}
    <div className="pe-pos">
      <div><div className="pe-r v"><span className="k">Entered</span><span className="mono">{p.entered_label} @ {usd(p.entry_px)} (ask)</span></div>
        <div className="pe-r v"><span className="k">Delta at entry · BTC</span><span className="mono">{dl(p.delta_in)} · {f0(p.btc_in)}</span></div>
        <div className="pe-r v"><span className="k">Size · premium paid</span><span className="mono">{p.size} ({+(p.btc_qty || 0).toFixed(3)} BTC) · {usd(prem)}</span></div></div>
      <div><div className="pe-r v"><span className="k">Now (mark)</span><span className="mono">{usd(p.mark)} · delta {dl(p.delta_now)}</span></div>
        <div className="pe-r v"><span className="k">P&amp;L</span><b className={`mono ${tone(p.pnl_usd)}`}>{usd(p.pnl_usd, true)} · {N(p.pnl_pct) == null ? '—' : `${sg(p.pnl_pct)}${Math.abs(p.pnl_pct).toFixed(1)} %`} · {inr(p.pnl_inr)}</b></div>
        <div className="pe-r v"><span className="k">Fees so far</span><span className="mono">{usd(p.fees_so_far, false, 2)}</span></div></div>
      <div><div className="pe-r v"><span className="k">Target +{f0(p.target_pct)} %</span><span className="mono up">{usd(p.target_px)}</span></div>
        <div className="pe-r v"><span className="k">Stop −{f0(p.stop_pct)} %</span><span className="mono down">{usd(p.stop_px)}</span></div>
        <div className="pe-r v"><span className="k">Max loss −{usd(p.max_loss_usd)} · time exit</span><span className="mono"><span className="down">{usd(p.max_loss_px)}</span> · {p.time_exit_label} (in {p.time_exit_in})</span></div></div>
    </div>
    <div className="pe-pos">
      <div className="pe-r v"><span className="k">Strike vs BTC</span><span className="mono l2">{N(p.itm_pct) == null ? '—'
        : <><span className="ln">{N(p.itm_pct) >= 0 ? 'ITM' : 'OTM'} by {Math.abs(p.itm_pct).toFixed(1)} % · BTC {f0(p.btc_in)} (at entry)</span><span className="ln">BTC now {f0(p.btc_now)}</span></>}</span></div>
      <div className="pe-r v"><span className="k">Stop away</span><span className="mono">{N(p.stop_away_usd) == null ? '—' : `${usd(p.stop_away_usd, false, 2)} (${sg(p.stop_away_pct)}${Math.abs(p.stop_away_pct)} %)`}</span></div>
      <div />
    </div>
    <LegBar title="stop · entry · now · target" good={N(p.mark) != null && +p.mark >= +p.entry_px} seg={[p.entry_px, p.mark]}
      marks={[{ k: 's', v: Math.max(N(p.stop_px) ?? 0, N(p.max_loss_px) ?? 0), l: `stop $${f0(Math.max(N(p.stop_px) ?? 0, N(p.max_loss_px) ?? 0))}`, c: 'var(--bad)' },
        { k: 'e', v: p.entry_px, l: `entry $${f0(p.entry_px)}`, c: 'var(--text)', rows: ['a0', 'a1', 'b1'] },
        { k: 'n', v: p.mark, l: `now $${f0(p.mark)}`, c: 'var(--blue)' },
        { k: 't', v: p.target_px, l: `target $${f0(p.target_px)}`, c: 'var(--ok)' }]} />
    <div className="rnote pe-note"><span>stop {usd(p.stop_px)} ← entry {usd(p.entry_px)} · now {usd(p.mark)} → target {usd(p.target_px)} · first hit closes ({p.note})</span>
      <button type="button" className="btn ghost small" disabled={busy} onClick={onExit}>Exit now…</button></div>
    <SlBox p={p} busy={busy} onSave={onSl} />
  </div>;
}

// Results count closed trades only; an open position is its own line (unrealised before fees · entry fees, counted when closed)
export const OpenNow = ({ t, what }) => (N(t?.open) ? <div className="pe-r v pe-open"><span className="k">Open now</span>
  <span className="mono wr">{t.open} {what}{t.open === 1 ? '' : 's'} · unrealised <span className={tone(t.open_unreal_usd)}>{usd(t.open_unreal_usd, true, 1)}</span> · fees {usd(t.open_fees_usd, false, 1)} (counted when closed)</span></div> : null);

const TOT_COLS = [['trades', 'Trades'], ['won', 'Won'], ['lost', 'Lost'], ['win_pct', 'Win %'], ['net_usd', 'Net $'], ['net_inr', 'Net ₹'], ['fees_usd', 'Fees $'],
  ['avg_usd', 'Avg $ / trade'], ['best_usd', 'Best $'], ['worst_usd', 'Worst $'], ['no_trade_days', 'No-trade days']];
const totCell = (k, v) => (k === 'win_pct' ? (N(v) == null ? '—' : `${f0(v)} %`) : k === 'net_inr' ? <span className={tone(v)}>{inr(v)}</span>
  : ['net_usd', 'avg_usd', 'best_usd', 'worst_usd'].includes(k) ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${f1(Math.abs(v))}`}</span>
    : k === 'fees_usd' ? (N(v) == null ? '—' : (+v).toFixed(2)) : f0(v));

function Trades() {
  const [mode, setMode] = useState(() => { try { return localStorage.getItem('bp.pe.mode') || 'all'; } catch { return 'all'; } });
  const [days, setDays] = useState(30);
  const [tr, setTr] = useState(null);
  const [open, setOpen] = useState(null);
  useEffect(() => {
    let alive = true;
    const get = () => api.peBuyTrades(mode, days).then((x) => { if (alive) setTr(x); }).catch(() => { if (alive) setTr((o) => o || { rows: [], totals: {} }); });
    get();
    const t = setInterval(get, 30000);
    return () => { alive = false; clearInterval(t); };
  }, [mode, days]);
  const pick = (m) => { setMode(m); try { localStorage.setItem('bp.pe.mode', m); } catch { /* private mode */ } };
  const rows = tr?.rows || [];
  const T = tr?.totals || {};
  return <div className="rpanel pe-p">
    <div className="ph pe-th"><b>Trades</b><span className="r"><Seg small opts={[['all', 'all'], ['paper', 'paper'], ['real', 'real']]} v={mode} set={pick} />
      <Seg small opts={[[7, '7 d'], [30, '30 d'], [90, '90 d']]} v={days} set={setDays} />
      <a className="btn ghost small" href={api.peBuyExportUrl(mode, days)}>CSV ⬇</a></span></div>
    <div className="pe-scroll"><table className="pe-t pe-tot"><thead><tr><th>Results · {days} d</th>{TOT_COLS.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
      <tbody>{['all', 'paper', 'real'].map((m) => <tr key={m} className={m === mode ? 'on' : ''} onClick={() => pick(m)}>
        <td>{m === 'all' ? 'All' : m === 'paper' ? 'Paper' : 'Real'}</td>{TOT_COLS.map(([k]) => <td key={k}>{totCell(k, T[m]?.[k])}</td>)}</tr>)}</tbody></table></div>
    <OpenNow t={T[mode]} what="put" />
    <div className="pe-scroll"><table className="pe-t">
      <thead><tr><th>Day</th><th>Mode</th><th>Put</th><th>Entry (IST)</th><th>Entry $</th><th>Δ in</th><th>BTC in</th><th>Exit (IST)</th><th>Exit $</th><th>Why</th>
        <th>BTC out</th><th>Fees $</th><th>P&amp;L $</th><th>P&amp;L ₹</th></tr></thead>
      <tbody>{rows.length ? rows.map((r) => (r.kind === 'no_trade'
        ? <tr key={`d${r.day}`}><td>{r.day_label}</td><td className="muted">—</td><td colSpan={12} className="pe-nt">{r.reason}</td></tr>
        : <React.Fragment key={r.id}><tr className="click" onClick={() => setOpen(open === r.id ? null : r.id)} title="the minute-by-minute detail">
          <td>{r.day_label}</td><td><ModeTag m={r.mode} /></td><td>{f0(r.strike)} P</td><td>{r.entry_label}</td><td>{f0(r.entry_px)}</td><td>{dl(r.delta_in)}</td>
          <td>{f0(r.btc_in)}</td><td>{r.exit_label}</td><td>{f0(r.exit_px)}</td><td>{r.why ? <span className={`pe-why ${WHY_BAD.has(r.why) ? 'bad' : ''}`}>{r.why}</span> : <span className="warn">open</span>}</td>
          <td>{f0(r.btc_out)}</td><td>{N(r.fees_usd) == null ? '—' : (+r.fees_usd).toFixed(2)}</td>
          <td className={tone(r.pnl_usd)}>{N(r.pnl_usd) == null ? '—' : `${sg(r.pnl_usd)}${f1(Math.abs(r.pnl_usd))}`}</td><td className={tone(r.pnl_inr)}>{N(r.pnl_inr) == null ? '—' : `${sg(r.pnl_inr)}${Math.abs(Math.round(r.pnl_inr)).toLocaleString('en-IN')}`}</td></tr>
          {open === r.id && <tr className="pe-path"><td colSpan={14}>{(r.path || []).length ? (r.path || []).map((x, i) => <span key={i}>{x.day} {x.label} · ${f0(x.mark)} · BTC {f0(x.btc)}</span>)
            : <span className="muted">no minute marks recorded</span>}</td></tr>}</React.Fragment>))
        : <tr><td colSpan={14} className="pe-nt">No trades or no-trade days in the last {days} days.</td></tr>}</tbody></table></div>
    <div className="rnote">each trade row opens its minute-by-minute marks (option mark · BTC) · P&amp;L after fees · ₹ at the USD/INR setting</div>
  </div>;
}

export default function PeBuyerPage({ tabs }) {
  const [d, reload, loadErr] = useLiveOr('crypto_pebuy', api.getPeBuy, 5000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      const st = r?.state || r;
      if (st && st.switches) push('crypto_pebuy', st);
      reload(); setErr('');
      return true;
    } catch (e) { setErr(e.message); return false; } finally { setBusy(false); }
  };
  const sw = d?.switches || {};
  const keys = d?.keys || {};
  const pos = useMemo(() => (Array.isArray(d?.positions) ? d.positions : []), [d]);
  const R = d?.rules || {};
  const setSw = (name, on) => {
    if (name === 'real' && on && !window.confirm('Turn REAL on?\n\nThe next entry sends real orders to Delta Exchange India with your API key (IOC limit at the ask, then market for the rest).')) return;
    if (name === 'kill' && on && !window.confirm('Kill switch: close the open put now and block new entries until it is turned off?')) return;
    run(() => api.peBuySwitch(name, on, name === 'real' && on));
  };
  const kill = () => { if (window.confirm('Kill: close the open put now and block new entries until the kill switch is turned off?')) run(api.peBuyKill); };
  const moveSl = async (id, price) => {
    const r = await api.peBuySl(id, price);
    if (r?.state?.switches) push('crypto_pebuy', r.state);
    reload();
    return r;
  };
  const exitNow = () => { if (window.confirm('Exit now?\n\nSells the open put at the bid (the mark when there is no bid).')) run(api.peBuyExit); };
  const chk = d?.check || {};
  const winTxt = d?.window_label || '';
  return <div className="rd pe">
    {tabs}
    <h1 className="pe-h1">₿ BTC put buyer · ITM put · once a day · trend-filtered</h1>
    <div className="pe-chips">
      <span className="rchip"><ModeTag m={d?.mode} /> · real {sw.real ? 'on' : 'off'}</span>
      <span className="rchip">capital <b>{usd(R.capital_usd)}</b></span>
      <span className="rchip">BTC <b className="mono">{usd(d?.btc)}</b> · Delta India</span>
      <span className="rchip">next check <b>{d?.next_check_label || '—'}</b> · in {d?.next_check_in || '—'}</span>
      <span className="rchip">day {d?.day_label || '5:30 PM → 5:29 PM IST'}</span>
    </div>
    {!d && loadErr && <div className="rbanner warn">The PE buyer is not on this server yet ({loadErr}).</div>}
    {err && <div className="rbanner bad">{err}</div>}
    {d?.real_error && <div className="rbanner bad">Delta real: {d.real_error.reason} · {d.real_error.what === 'exit' ? 'exit not done' : 'paper used'} · {d.real_error.at_label}</div>}
    <div className="pe-grid">
      <div className="rpanel pe-p">
        <div className="ph"><b>Switches</b><span className="r">this strategy only</span></div>
        <div className="pe-r"><Switch on={!!sw.enabled} disabled={busy || !d} onChange={(x) => setSw('enabled', x)} /><b>Enabled</b><span className="k">checks {winTxt} IST</span></div>
        <div className="pe-r"><Switch on={!!sw.paper} disabled={busy || !d} onChange={(x) => setSw('paper', x)} /><b>Paper</b><span className="k">fills ask in / bid out · mark checks every 5 s</span></div>
        <div className="pe-r"><Switch red on={!!sw.real} disabled={busy || !d || (!keys.ready && !sw.real)} onChange={(x) => setSw('real', x)}
          title={keys.ready ? 'confirm to turn on' : 'needs both keys in .env'} /><b>Real</b>
          <span className={`k ${keys.ready ? '' : 'warn'}`}>{keys.ready ? 'keys set · confirm on' : `needs DELTA_API_KEY / SECRET in .env · confirm on`}
            <small className="muted"> (key {keys.api_key || 'not set'} · secret {keys.api_secret || 'not set'})</small></span></div>
        <div className="pe-r"><Switch on={!!sw.telegram} disabled={busy || !d} onChange={(x) => setSw('telegram', x)} /><b>Telegram</b><span className="k">entry · exit · no-trade reason</span></div>
        <div className="pe-r"><Switch red on={!!sw.kill} disabled={busy || !d} onChange={(x) => setSw('kill', x)} /><b>Kill switch</b><span className="k">closes the put · no new entries</span>
          <button type="button" className="btn danger small" disabled={busy || !d} onClick={kill}>Kill</button></div>
        {d?.health?.line && <div className="rnote" style={{ overflowWrap: 'anywhere' }}>
          <span className={d.health.line.tone === 'red' ? 'down' : ''}>{d.health.line.text}</span>
          {d.health.line.detail ? <small> · last error: {d.health.line.detail}</small> : null}</div>}
      </div>
      <div className="rpanel pe-p">
        <div className="ph"><b>Today's check</b><span className="r">{chk.date_label || ''} · window {winTxt}</span></div>
        {(chk.rows || []).map((x) => <div className="pe-r v" key={x.key}><span className="k">{x.label}</span><span className="mono">{x.value}</span><Tick ok={x.ok} /></div>)}
        {chk.decided ? <div className={`rnote ${chk.decided.decision === 'trade' ? 'up' : ''}`}>{chk.decided.decision === 'trade' ? 'Decided: a put was bought this trading day.' : chk.decided.reason}</div>
          : <div className="rnote">{chk.note}{!sw.enabled ? ' · switched off: no check runs' : ''}{d?.market_label ? ` · values read ${d.market_label}` : ' · values appear once the strategy runs'}</div>}
      </div>
      <Rules d={d} busy={busy} save={(v) => run(() => api.peBuyRules({ values: v }))} reset={() => run(() => api.peBuyRules({ reset: true }))} />
    </div>
    {pos.length ? pos.map((p) => <Position key={p.id} p={p} busy={busy} onExit={exitNow} onSl={(x) => moveSl(p.id, x)} />)
      : <div className="rpanel pe-p"><div className="ph pe-gh"><b>Open position</b><span className="r">none <GuideLink id="guide-pebuy" /></span></div>
        <p className="muted small rempty">No put open · {sw.enabled ? `the next check is at ${d?.next_check_label || '—'}` : 'switch Enabled on to check the window'}.</p></div>}
    <Trades />
  </div>;
}
