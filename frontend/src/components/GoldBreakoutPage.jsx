import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import { Switch, Seg } from './ui2';
import { SlBox, GuideLink, OpenNow } from './PeBuyerPage';

// 🥇 Gold breakout: the XAUTUSD perpetual on Delta Exchange India. The 6:00–6:30 IST candle sets the box; a 7:00 / 7:30 close
// outside it sets a plan (trigger ± 0.1 × ATR); the fill opens two units — A to a 3R target, B trailed 1.5 × ATR — on one
// shared stop (break-even at 1R), out by 4:00 AM next day. Reads GET /api/crypto/goldbrk/state (stream topic
// "crypto_goldbrk", a 3 s re-read when the stream is quiet) and /goldbrk/trades; switches, rules, "Exit now…", "Kill" and the
// REAL stop move go through PUT /goldbrk/switch, PUT /goldbrk/rules, POST /goldbrk/exit, POST /goldbrk/kill and PUT
// /goldbrk/sl. Every number comes from the server; the page only formats and draws (12-hour IST labels are the server's).

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-US'));
const f1 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const f2 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const sg = (v) => (+v > 0 ? '+' : +v < 0 ? '−' : '');
const usd = (v, sign = false, dp = 0) => (N(v) == null ? '—' : `${sign ? sg(v) : +v < 0 ? '−' : ''}$${Math.abs(+v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })}`);
const inr = (v) => (N(v) == null ? '—' : `${sg(v)}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
const tone = (v) => (N(v) == null ? '' : +v > 0 ? 'up' : +v < 0 ? 'down' : '');
const Tick = ({ ok }) => (ok === true ? <b className="up">✓</b> : ok === false ? <b className="down">✗</b> : <b className="warn">…</b>);
const ModeTag = ({ m }) => <span className={`pe-tag ${m === 'real' ? 'real' : 'paper'}`}>{m === 'real' ? 'REAL' : 'PAPER'}</span>;
const WHY_BAD = new Set(['stop', 'stop (Delta)', 'time', 'kill', 'exit now']);
const COL = { warn: 'var(--warn)', bad: 'var(--bad)', ok: 'var(--ok)', violet: '#a78bfa' };

// The day chart: 30m candles from the box start, the box band, the plan / position lines and the trail stop path (SVG, no library)
// Labels whose rows would overlap are pushed apart (at least `gap` px), keeping their order
const spread = (ys, gap, lo, hi) => {
  const o = ys.map((v, i) => ({ v, i })).sort((a, b) => a.v - b.v);
  for (let k = 1; k < o.length; k++) o[k].v = Math.max(o[k].v, o[k - 1].v + gap);
  const over = o.length ? o[o.length - 1].v - hi : 0;
  if (over > 0) o.forEach((x) => { x.v = Math.max(lo, x.v - over); });
  const out = []; o.forEach((x) => { out[x.i] = x.v; });
  return out;
};

function DayChart({ c }) {
  // drawn at the box's own pixel width, so the text stays 10–11 px at 390 and at 1600 px
  const box = useRef(null);
  const [W, setW] = useState(760);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(([e]) => { const w = Math.round(e.contentRect.width); if (w > 0) setW(w); });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return <div ref={box}><DaySvg c={c} W={W} /></div>;
}

function DaySvg({ c, W }) {
  const H = W < 600 ? 230 : 300, L = 8, R = W - 8, TOP = 26, BOT = H - 26;
  const cs = c?.candles || [];
  const vals = [...cs.flatMap((x) => [x.h, x.l]), ...(c?.box ? [c.box.hi, c.box.lo] : []), ...(c?.lines || []).map((x) => x.v), ...(c?.trail || []).map((x) => x.v)].filter((v) => N(v) != null);
  if (!vals.length) return <p className="muted small rempty">No candles yet · the chart fills from the box candle ({c?.day_label || 'today'}).</p>;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = Math.max((hi - lo) * 0.08, 1);
  lo -= pad; hi += pad;
  const y = (v) => TOP + (hi - v) / (hi - lo) * (BOT - TOP);
  const slots = Math.max(cs.length, 10);
  const step = (R - L) / slots;
  const x = (i) => L + step * (i + 0.5);
  const xt = (t) => {
    if (!cs.length) return L;
    const i = (t - cs[0].t) / 1800;
    return Math.max(L, Math.min(R, x(i)));
  };
  const every = Math.ceil(cs.length / 12) || 1;
  const trail = (c?.trail || []).filter((p) => N(p.v) != null);
  const tpts = [];
  trail.forEach((p, i) => { const xx = xt(p.t); if (i) tpts.push(`${xx},${y(trail[i - 1].v)}`); tpts.push(`${xx},${y(p.v)}`); });
  const lines = (c?.lines || []).filter((l) => N(l.v) != null);
  const ly = spread(lines.map((l) => y(l.v) - 3), 12, 10, BOT - 2);
  if (trail.length) tpts.push(`${x(cs.length - 1) + step / 2},${y(trail[trail.length - 1].v)}`);
  return <svg className="gd-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="today's 30-minute candles">
    {c.box && <><rect x={L} y={y(c.box.hi)} width={R - L} height={Math.max(1, y(c.box.lo) - y(c.box.hi))} style={{ fill: 'var(--blue)', fillOpacity: 0.1, stroke: 'var(--blue)' }} strokeDasharray="4 3" />
      <text x={R} y={y(c.box.hi) - 4} textAnchor="end" fontSize="11" style={{ fill: 'var(--blue)' }}>{c.box.label}</text></>}
    {lines.map((l, i) => <g key={l.k}><line x1={L} x2={R} y1={y(l.v)} y2={y(l.v)} style={{ stroke: COL[l.c] || 'var(--muted)' }} strokeDasharray="5 4" />
      <text x={L + 4} y={ly[i]} fontSize="10.5" style={{ fill: COL[l.c] || 'var(--muted)' }}>{l.label}</text></g>)}
    {cs.map((k, i) => {
      const up = k.c >= k.o, col = up ? 'var(--ok)' : 'var(--bad)';
      return <g key={k.t}><line x1={x(i)} x2={x(i)} y1={y(k.h)} y2={y(k.l)} style={{ stroke: col }} />
        <rect x={x(i) - Math.min(9, step * 0.3)} y={y(Math.max(k.o, k.c))} width={Math.min(18, step * 0.6)} height={Math.max(1, Math.abs(y(k.o) - y(k.c)))} style={{ fill: col }} />
        {i % every === 0 && <text x={x(i)} y={H - 6} fontSize="10" textAnchor="middle" style={{ fill: 'var(--muted)' }}>{k.label}</text>}</g>;
    })}
    {tpts.length > 1 && <polyline fill="none" strokeWidth="2" points={tpts.join(' ')} style={{ stroke: 'var(--ok)' }} />}
    {(c.signals || []).map((s, i) => <text key={s.t} x={xt(s.t)} y={11 + i * 12} fontSize="10.5" textAnchor={xt(s.t) > W / 2 ? 'end' : 'start'} style={{ fill: 'var(--warn)' }}>{s.label}</text>)}
  </svg>;
}

function Rules({ d, busy, save, reset }) {
  const saved = d?.rules;
  const [v, setV] = useState(saved || {});
  const [dirty, setDirty] = useState(false);
  useEffect(() => { if (saved && !dirty) setV(saved); }, [saved, dirty]);
  const set = (k, x) => { setV((o) => ({ ...o, [k]: x })); setDirty(true); };
  const inp = (k) => <input className="pe-in" value={v[k] ?? ''} onChange={(e) => set(k, e.target.value)} aria-label={k} />;
  const days = Array.isArray(v.days) ? v.days : [];
  const size = Math.max(0, Math.floor(Number(v.size) || 0));
  const a = Math.floor(size / 2), b = size - a;
  const go = async () => { if (await save(v)) setDirty(false); };
  const back = async () => { if (window.confirm('Reset every Gold breakout rule to its default?') && await reset()) setDirty(false); };
  return <div className="rpanel pe-p">
    <div className="ph"><b>Rules</b><span className="r">edit here · Save · used from the next day</span></div>
    <div className="pe-r"><span className="k">Box candle (IST)</span>{inp('box_start')}<span className="muted">–</span>{inp('box_end')}</div>
    <div className="pe-r"><span className="k">Signal candle closes</span>{inp('sig_first')}<span className="muted">–</span>{inp('sig_last')}</div>
    <div className="pe-r"><span className="k">ATR length · entry buffer × ATR</span>{inp('atr_len')}<span className="muted">–</span>{inp('buffer_atr')}</div>
    <div className="pe-r"><span className="k">Plan valid (candles)</span>{inp('valid_candles')}</div>
    <div className="pe-r"><span className="k">R cap (points)</span>{inp('r_cap')}</div>
    <div className="pe-r"><span className="k">Unit A target (R)</span>{inp('target_r')}</div>
    <div className="pe-r"><span className="k">Break-even at (R)</span>{inp('be_r')}</div>
    <div className="pe-r"><span className="k">Trail starts at (R) · × ATR</span>{inp('trail_r')}<span className="muted">–</span>{inp('trail_atr')}</div>
    <div className="pe-r"><span className="k">Time exit (IST, next day)</span>{inp('time_exit')}</div>
    <div className="pe-r"><span className="k">Total size (contracts · 1000 = 1 XAUT)</span>{inp('size')}<small className="muted gd-split">{a ? `A ${a} · B ${b}` : `A skipped · B ${b}`}</small></div>
    <div className="pe-r pe-days"><span className="k">Trading days</span><span className="pe-dsw">{(d?.days || []).map((n, i) => (
      <span key={n}><Switch on={!!days[i]} onChange={(x) => set('days', days.map((y, j) => (j === i ? x : y)))} title={n} /><small>{n}</small></span>))}</span></div>
    <div className="pe-r"><span className="k">Capital ($) · USD → ₹</span>{inp('capital_usd')}{inp('usd_inr')}</div>
    <div className="pe-r"><span className="k" />
      <button type="button" className="btn small" disabled={busy || !dirty} onClick={go}>Save</button>
      <button type="button" className="btn ghost small" disabled={busy} onClick={back}>Reset</button></div>
  </div>;
}

function Position({ p, busy, onExit, onSl }) {
  return <div className="rpanel pe-p">
    <div className="ph pe-gh"><b>Open position · {p.mode === 'real' ? 'real' : 'paper'}</b>
      <span className="r">{(p.side || '').toUpperCase()} · entered {p.entered_label} @ {f2(p.fill_px)} · R {f2(p.r)}{p.r_capped ? ' (capped)' : ''} <GuideLink id="guide-goldbrk" /></span></div>
    {p.exit_error && <div className="rbanner bad">Exit failed on Delta: {p.exit_error} · the position is still open · “Exit now…” tries again</div>}
    {p.sl_alert && <div className="rbanner bad">{p.sl_alert}</div>}
    <div className="gd-two">
      <div>
        {(p.units || []).map((u) => <div className="pe-r v" key={u.unit}><span className="k">Unit {u.unit} · {f0(u.size)} ({u.role})</span>
          <span className="mono">{u.text} · <span className={tone(u.pnl_usd)}>{usd(u.pnl_usd, true, 2)}</span></span>{u.state === 'closed' ? <Tick ok={u.pnl_usd > 0} /> : null}</div>)}
        <div className="pe-r v"><span className="k">Shared stop</span><span className="mono down">{p.stop_label}</span></div>
        <div className="pe-r v"><span className="k">Stop moves</span><span className="mono wr gd-log">{(p.stop_log || []).length
          ? p.stop_log.map((x, i) => <span key={i}>{x.label} {x.text}</span>) : '—'}</span></div>
      </div>
      <div>
        <div className="pe-r v"><span className="k">P&amp;L (both units, after fees)</span><b className={`mono ${tone(p.pnl_usd)}`}>{usd(p.pnl_usd, true, 2)} · {inr(p.pnl_inr)}</b></div>
        <div className="pe-r v"><span className="k">Now · best price since entry</span><span className="mono">{f2(p.mark)} · {f2(p.best_px)}{N(p.gain_r) != null ? ` · ${sg(p.gain_r)}${Math.abs(p.gain_r).toFixed(2)}R` : ''}</span></div>
        <div className="pe-r v"><span className="k">ATR now</span><span className="mono">{f2(p.atr_now)}</span></div>
        <div className="pe-r v"><span className="k">Time exit</span><span className="mono">{p.time_exit_label} · in {p.time_exit_in}</span></div>
        <div className="pe-r v"><span className="k" /><button type="button" className="btn ghost small" disabled={busy} onClick={onExit}>Exit now…</button></div>
      </div>
    </div>
    <SlBox p={{ ...p, delta_sl: p.delta_sl ?? p.stop_px }} busy={busy} onSave={onSl} />
  </div>;
}

const TOT_COLS = [['trades', 'Trades'], ['units', 'Units'], ['won', 'Won'], ['lost', 'Lost'], ['win_pct', 'Win %'], ['net_usd', 'Net $'], ['net_inr', 'Net ₹'],
  ['fees_usd', 'Fees $'], ['avg_usd', 'Avg / unit $'], ['best_usd', 'Best'], ['worst_usd', 'Worst'], ['stops', 'Stops'], ['targets', 'Targets'],
  ['time_exits', 'Time exits'], ['no_trade_days', 'No-trade days']];
const totCell = (k, v) => (k === 'win_pct' ? (N(v) == null ? '—' : `${f0(v)} %`) : k === 'net_inr' ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${Math.abs(Math.round(v)).toLocaleString('en-IN')}`}</span>
  : ['net_usd', 'avg_usd', 'best_usd', 'worst_usd'].includes(k) ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${f2(Math.abs(v))}`}</span>
    : k === 'fees_usd' ? (N(v) == null ? '—' : f2(v)) : f0(v));

function Book() {
  const [mode, setMode] = useState(() => { try { return localStorage.getItem('bp.gd.mode') || 'all'; } catch { return 'all'; } });
  const [days, setDays] = useState(30);
  const [tr, setTr] = useState(null);
  useEffect(() => {
    let alive = true;
    const get = () => api.goldTrades(mode, days).then((x) => { if (alive) setTr(x); }).catch(() => { if (alive) setTr((o) => o || { rows: [], totals: {} }); });
    get();
    const t = setInterval(get, 30000);
    return () => { alive = false; clearInterval(t); };
  }, [mode, days]);
  const pick = (m) => { setMode(m); try { localStorage.setItem('bp.gd.mode', m); } catch { /* private mode */ } };
  const rows = tr?.rows || [];
  const T = tr?.totals || {};
  let prev = null;
  return <>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Results</b><span className="r"><Seg small opts={[[7, '7 d'], [30, '30 d'], [90, '90 d']]} v={days} set={setDays} /></span></div>
      <div className="pe-scroll"><table className="pe-t pe-tot"><thead><tr><th>Mode · {days} d</th>{TOT_COLS.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
        <tbody>{['all', 'paper', 'real'].map((m) => <tr key={m} className={m === mode ? 'on' : ''} onClick={() => pick(m)}>
          <td>{m === 'all' ? <b>All</b> : <ModeTag m={m} />}</td>{TOT_COLS.map(([k]) => <td key={k}>{totCell(k, T[m]?.[k])}</td>)}</tr>)}</tbody></table></div>
      <OpenNow t={T[mode]} what="unit" />
    </div>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Trades</b><span className="r"><span className="muted small">one row per unit</span>
        <Seg small opts={[['all', 'all'], ['paper', 'paper'], ['real', 'real']]} v={mode} set={pick} />
        <a className="btn ghost small" href={api.goldExportUrl(mode, days)}>CSV ⬇</a></span></div>
      <div className="pe-scroll"><table className="pe-t">
        <thead><tr><th>Day</th><th>Mode</th><th>Unit</th><th>Side</th><th>Size</th><th>In (IST)</th><th>Entry</th><th>R</th><th>Exit</th><th>Exit px</th><th>Why</th>
          <th>Fees $</th><th>P&amp;L $</th><th>P&amp;L ₹</th></tr></thead>
        <tbody>{rows.length ? rows.map((r, i) => {
          const grp = r.day !== prev ? 'ss-grp' : '';
          prev = r.day;
          if (r.kind !== 'unit') return <tr key={`d${r.day}`} className={grp}><td>{r.day_label}</td><td className="muted">—</td><td colSpan={12} className="pe-nt">{r.reason}</td></tr>;
          return <tr key={r.id ?? i} className={grp}>
            <td>{r.day_label}</td><td><ModeTag m={r.mode} /></td><td>{r.unit}</td><td>{(r.side || '').toUpperCase()}</td><td>{f0(r.size)}</td><td>{r.entry_label}</td>
            <td>{f2(r.entry_px)}</td><td>{f2(r.r)}</td><td>{r.exit_label}</td><td>{f2(r.exit_px)}</td>
            <td>{r.why ? <span className={`pe-why ${WHY_BAD.has(r.why) ? 'bad' : ''}`}>{r.why}</span> : <span className="warn">open</span>}</td>
            <td>{N(r.fees_usd) == null ? '—' : f2(r.fees_usd)}</td>
            <td className={tone(r.pnl_usd)}>{N(r.pnl_usd) != null ? `${sg(r.pnl_usd)}${f2(Math.abs(r.pnl_usd))}`
              : N(r.open_pnl_usd) != null ? <span className="ss-live" title="live, before fees">open · {sg(r.open_pnl_usd)}{f2(Math.abs(r.open_pnl_usd))}</span> : '—'}</td>
            <td className={tone(r.pnl_inr)}>{N(r.pnl_inr) == null ? '—' : `${sg(r.pnl_inr)}${Math.abs(Math.round(r.pnl_inr)).toLocaleString('en-IN')}`}</td></tr>;
        }) : <tr><td colSpan={14} className="pe-nt">No units, no-trade days or days off in the last {days} days.</td></tr>}</tbody></table></div>
      <div className="rnote">P&amp;L after fees · ₹ at the USD → ₹ setting · a no-trade day or a day off is its own row</div>
    </div>
  </>;
}

export default function GoldBreakoutPage({ tabs }) {
  const [d, reload, loadErr] = useLiveOr('crypto_goldbrk', api.getGold, 3000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      const st = r?.state || r;
      if (st && st.switches) push('crypto_goldbrk', st);
      reload(); setErr('');
      return true;
    } catch (e) { setErr(e.message); return false; } finally { setBusy(false); }
  };
  const sw = d?.switches || {};
  const keys = d?.keys || {};
  const pos = useMemo(() => d?.position || null, [d]);
  const R = d?.rules || {};
  const plan = d?.plan || {};
  const setSw = (name, on) => {
    if (name === 'real' && on && !window.confirm('Turn REAL on?\n\nThe next plan rests a real stop entry for XAUT on Delta Exchange India with your API key, with its stop on Delta.')) return;
    if (name === 'kill' && on && !window.confirm('Kill switch: close both units now, cancel the plan and block new plans until it is turned off?')) return;
    run(() => api.goldSwitch(name, on, name === 'real' && on));
  };
  const kill = () => { if (window.confirm('Kill: close both units now, cancel the plan and block new plans until the kill switch is turned off?')) run(api.goldKill); };
  const exitNow = () => { if (window.confirm('Exit now?\n\nCloses every open unit at the market (the bid for a long, the ask for a short).')) run(api.goldExit); };
  const moveSl = async (id, price) => {
    const r = await api.goldSl(id, price);
    if (r?.state?.switches) push('crypto_goldbrk', r.state);
    reload();
    return r;
  };
  return <div className="rd pe ss gd">
    {tabs}
    <h1 className="pe-h1">🥇 Gold morning range breakout · XAUT/USD perp · 2 units{pos ? null : <> <GuideLink id="guide-goldbrk" /></>}</h1>
    <div className="pe-chips">
      <span className="rchip"><ModeTag m={d?.mode} /> · real {sw.real ? 'on' : 'off'}</span>
      <span className="rchip">capital <b>{usd(R.capital_usd)}</b></span>
      <span className="rchip">XAUT <b className="mono">{usd(d?.price, false, 2)}</b> · Delta India</span>
      <span className="rchip">ATR({R.atr_len || 14}) 30m <b className="mono">{f1(d?.atr)}</b></span>
      <span className="rchip">time exit <b>{d?.time_exit_label || '—'}</b> next day</span>
    </div>
    {!d && loadErr && <div className="rbanner warn">The Gold breakout is not on this server yet ({loadErr}).</div>}
    {err && <div className="rbanner bad">{err}</div>}
    {d?.real_error && <div className="rbanner bad">Delta real: {d.real_error.reason} · {d.real_error.what === 'exit' ? 'exit not done' : 'paper used'} · {d.real_error.at_label}</div>}
    {(d?.sl_alerts || []).map((x) => <div key={x} className="rbanner bad">{x}</div>)}
    <div className="rpanel pe-p">
      <div className="ph"><b>Today · {d?.chart?.day_label || d?.day_label || ''}</b><span className="r">30-minute candles · IST</span></div>
      <DayChart c={d?.chart} />
    </div>
    <div className="pe-grid">
      <div className="rpanel pe-p">
        <div className="ph"><b>Switches</b><span className="r">this strategy only</span></div>
        <div className="pe-r"><Switch on={!!sw.enabled} disabled={busy || !d} onChange={(x) => setSw('enabled', x)} /><b>Enabled</b><span className="k">box {d?.box_label || '—'} · signals {d?.signals_label || '—'}</span></div>
        <div className="pe-r"><Switch on={!!sw.paper} disabled={busy || !d} onChange={(x) => setSw('paper', x)} /><b>Paper</b><span className="k">market fills · price checks every 2 s</span></div>
        <div className="pe-r"><Switch red on={!!sw.real} disabled={busy || !d || (!keys.ready && !sw.real)} onChange={(x) => setSw('real', x)}
          title={keys.ready ? 'confirm to turn on' : 'needs both keys in .env'} /><b>Real</b>
          <span className={`k ${keys.ready ? '' : 'warn'}`}>{keys.ready ? 'off by default · entry + stop rest on Delta · confirm on' : 'needs DELTA_API_KEY / SECRET in .env · confirm on'}</span></div>
        <div className="pe-r"><Switch on={!!sw.telegram} disabled={busy || !d} onChange={(x) => setSw('telegram', x)} /><b>Telegram</b><span className="k">plan · entry · stop moves · exits</span></div>
        <div className="pe-r"><Switch red on={!!sw.kill} disabled={busy || !d} onChange={(x) => setSw('kill', x)} /><b>Kill switch</b><span className="k">closes both units · cancels the plan</span>
          <button type="button" className="btn danger small" disabled={busy || !d} onClick={kill}>Kill</button></div>
        {d?.health?.line && <div className="rnote" style={{ overflowWrap: 'anywhere' }}>
          <span className={d.health.line.tone === 'red' ? 'down' : ''}>{d.health.line.text}</span>
          {d.health.line.detail ? <small> · last error: {d.health.line.detail}</small> : null}</div>}
      </div>
      <div className="rpanel pe-p">
        <div className="ph"><b>Today's plan</b><span className="r">{d?.day_name || ''} · day {d?.day_on ? 'on' : 'off'}{plan.mode ? ` · ${plan.mode}` : ''}</span></div>
        {(plan.rows || []).map((x) => <div className="pe-r v" key={x.key}><span className="k">{x.label}</span><span className="mono">{x.value}</span><Tick ok={x.ok} /></div>)}
        {(plan.log || []).length ? <div className="rnote pe-sllog">{plan.log.map((x, i) => <span key={i}>{x}</span>)}</div> : null}
        <div className="rnote">Flips only on the signal closes; a flipped plan gets a fresh validity. Unfilled by its expiry → no trade today.{!sw.enabled ? ' · switched off: no plan is made' : ''}</div>
      </div>
      <Rules d={d} busy={busy} save={(v) => run(() => api.goldRules({ values: v }))} reset={() => run(() => api.goldRules({ reset: true }))} />
    </div>
    {pos ? <Position p={pos} busy={busy} onExit={exitNow} onSl={(x) => moveSl(pos.id, x)} />
      : <div className="rpanel pe-p"><div className="ph pe-gh"><b>Open position</b><span className="r">none <GuideLink id="guide-goldbrk" /></span></div>
        <p className="muted small rempty">No position open · {sw.enabled ? `the next box is ${d?.next_box_label || '—'}` : 'switch Enabled on to trade the morning range'}.</p></div>}
    <Book />
  </div>;
}
