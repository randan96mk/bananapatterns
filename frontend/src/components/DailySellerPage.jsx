import React, { useEffect, useMemo, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import { Switch, Seg } from './ui2';
import { SlBox, LegBar, GuideLink, OpenNow } from './PeBuyerPage';

// ₿ BTC · Daily seller: one BTC daily-expiry option sold each afternoon (16:00–16:04 IST) on Delta Exchange India — a put
// when BTC is above its 1h EMA 200, a call when below — the strike with |delta| nearest 0.40 (never above), stop 2× the sell,
// target the premium ≤ $1, time exit 5:28 PM. Reads GET /api/crypto/dailysell/state (stream topic "crypto_dailysell", a 5 s
// re-read when the stream is quiet) and /dailysell/trades; the switches, the rules, "Exit now…", "Kill" and a REAL leg's SL
// move go through PUT /dailysell/switch, PUT /dailysell/rules, POST /dailysell/exit, POST /dailysell/kill and PUT
// /dailysell/sl. Every number comes from the server; the page only formats (12-hour IST labels are the server's).

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-US'));
const f1 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const f2 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const px = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { maximumFractionDigits: 2 }));
const sg = (v) => (+v > 0 ? '+' : +v < 0 ? '−' : '');
const usd = (v, sign = false, dp = 0) => (N(v) == null ? '—' : `${sign ? sg(v) : +v < 0 ? '−' : ''}$${Math.abs(+v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })}`);
const inr = (v) => (N(v) == null ? '—' : `${sg(v)}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
const dl = (v) => (N(v) == null ? '—' : `${+v < 0 ? '−' : ''}${Math.abs(+v).toFixed(2)}`);
const tone = (v) => (N(v) == null ? '' : +v > 0 ? 'up' : +v < 0 ? 'down' : '');
const Tick = ({ ok }) => (ok === true ? <b className="up">✓</b> : ok === false ? <b className="down">✗</b> : <b className="warn">…</b>);
const ModeTag = ({ m }) => <span className={`pe-tag ${m === 'real' ? 'real' : 'paper'}`}>{m === 'real' ? 'REAL' : 'PAPER'}</span>;
const WHY_BAD = new Set(['stop', 'stop (Delta)', 'time', 'expiry', 'loss cap', 'kill', 'exit now']);

function Rules({ d, busy, save, reset }) {
  const saved = d?.rules;
  const [v, setV] = useState(saved || {});
  const [dirty, setDirty] = useState(false);
  useEffect(() => { if (saved && !dirty) setV(saved); }, [saved, dirty]);
  const set = (k, x) => { setV((o) => ({ ...o, [k]: x })); setDirty(true); };
  const inp = (k) => <input className="pe-in" value={v[k] ?? ''} onChange={(e) => set(k, e.target.value)} aria-label={k} />;
  const tfs = d?.timeframes || ['1h'];
  const days = Array.isArray(v.days) ? v.days : [];
  const go = async () => { if (await save(v)) setDirty(false); };
  const back = async () => { if (window.confirm('Reset every Daily seller rule to its default?') && await reset()) setDirty(false); };
  return <div className="rpanel pe-p">
    <div className="ph"><b>Rules</b><span className="r">edit here · Save · used from the next check</span></div>
    <div className="pe-r"><span className="k">Check window (IST)</span>{inp('win_start')}<span className="muted">–</span>{inp('win_end')}</div>
    <div className="pe-r"><span className="k">EMA length · TF</span>{inp('ema_len')}
      <select className="pe-in" value={v.ema_tf ?? ''} onChange={(e) => set('ema_tf', e.target.value)} aria-label="ema_tf">{tfs.map((x) => <option key={x} value={x}>{x}</option>)}</select></div>
    <div className="pe-r"><span className="k">Target delta (abs, not above)</span>{inp('target_delta')}</div>
    <div className="pe-r"><span className="k">Size (contracts · 1000 = 1 BTC)</span>{inp('size')}</div>
    <div className="pe-r"><span className="k">Stop · option reaches × sell</span>{inp('stop_mult')} ×</div>
    <div className="pe-r"><span className="k">Target · option at or below ($ premium)</span>$ {inp('target_usd')}</div>
    <div className="pe-r"><span className="k">Time exit (IST)</span>{inp('time_exit')}</div>
    <div className="pe-r"><span className="k">Day loss cap ($, 0 = off)</span>$ {inp('loss_cap_usd')}</div>
    <div className="pe-r pe-days"><span className="k">Trading days</span><span className="pe-dsw">{(d?.days || []).map((n, i) => (
      <span key={n}><Switch on={!!days[i]} onChange={(x) => set('days', days.map((y, j) => (j === i ? x : y)))} title={n} /><small>{n}</small></span>))}</span></div>
    <div className="pe-r"><span className="k">Capital ($) · USD → ₹</span>{inp('capital_usd')}{inp('usd_inr')}</div>
    <div className="pe-r"><span className="k" />
      <button type="button" className="btn small" disabled={busy || !dirty} onClick={go}>Save</button>
      <button type="button" className="btn ghost small" disabled={busy} onClick={back}>Reset</button></div>
  </div>;
}

function LegCard({ p, busy, onExit, onSl }) {
  const profit = N(p.mark) != null && +p.mark < +p.entry_px;       // a sold option gains as it falls
  const vs = N(p.strike_vs_btc_pct) == null ? '—'
    : <><span className="ln">{(+p.strike_vs_btc_pct).toFixed(1)} % {p.strike_side} BTC {f0(p.btc_in)} (at entry)</span><span className="ln">BTC now {f0(p.btc_now)}</span></>;
  return <div className="rpanel pe-p">
    <div className="ph pe-gh"><b>Open leg · {p.mode === 'real' ? 'real' : 'paper'}</b><span className="r">sold {p.entered_label} · expiry {p.expiry_label} <GuideLink id="guide-dailysell" /></span></div>
    {p.exit_error && <div className="rbanner bad">Buy-back failed on Delta: {p.exit_error} · the leg is still open · “Exit now…” tries again</div>}
    {p.sl_alert && <div className="rbanner bad">{p.sl_alert}</div>}
    <div className="gd-two">
      <div>
        <div className="pe-r v"><span className="k">{p.label} · {f0(p.size)} ({+(p.btc_qty || 0).toFixed(3)} BTC)</span><span className="mono">sold @ {usd(p.entry_px, false, 2)} ({p.mode === 'real' ? 'fill' : 'bid'}) · Δ {dl(p.delta_in)}</span></div>
        <div className="pe-r v"><span className="k">Now (mark)</span><span className="mono">{usd(p.mark, false, 2)}</span></div>
        <div className="pe-r v"><span className="k">Stop {px(p.stop_mult)}× · target {usd(p.target_usd)}</span>
          <span className="mono"><span className="down">{usd(p.stop_px, false, 2)}</span> · <span className="up">{usd(p.target_px, false, 2)}</span></span></div>
        <div className="pe-r v"><span className="k">Stop away</span><span className="mono">{N(p.stop_away_usd) == null ? '—' : `${usd(p.stop_away_usd, false, 2)} (${sg(p.stop_away_pct)}${f0(Math.abs(p.stop_away_pct))} %)`}</span></div>
        <div className="pe-r v"><span className="k">Premium kept</span><span className={`mono ${tone(p.kept_pct)}`}>{N(p.kept_pct) == null ? '—' : `${f0(p.kept_pct)} % of ${usd(p.entry_px, false, 2)}`}</span></div>
      </div>
      <div>
        <div className="pe-r v"><span className="k">P&amp;L · fees</span><b className={`mono ${tone(p.pnl_usd)}`}>{usd(p.pnl_usd, true, 2)} · {inr(p.pnl_inr)} · fees {usd(p.fees_so_far, false, 1)}</b></div>
        <div className="pe-r v"><span className="k">Strike vs BTC</span><span className="mono l2">{vs}</span></div>
        <div className="pe-r v"><span className="k">Time exit</span><span className="mono">{p.time_exit_label} · in {p.time_exit_in}</span></div>
        <div className="pe-r v"><span className="k" /><button type="button" className="btn ghost small" disabled={busy} onClick={onExit}>Exit now…</button></div>
      </div>
    </div>
    <LegBar title="target · now · sold · stop" good={profit} seg={[p.entry_px, p.mark]}
      marks={[{ k: 't', v: p.target_px, l: `target $${px(p.target_px)}`, c: 'var(--ok)' },
        { k: 's', v: p.entry_px, l: `sold $${px(p.entry_px)}`, c: 'var(--text)', rows: ['a0', 'a1', 'b1'] },
        { k: 'n', v: p.mark, l: `now $${px(p.mark)}`, c: 'var(--blue)' },
        { k: 'x', v: p.stop_px, l: `stop $${px(p.stop_px)}`, c: 'var(--bad)' }]} />
    <SlBox p={p} busy={busy} onSave={onSl} />
  </div>;
}

const TOT_COLS = [['trades', 'Trades'], ['won', 'Won'], ['lost', 'Lost'], ['win_pct', 'Win %'], ['net_usd', 'Net $'], ['net_inr', 'Net ₹'],
  ['fees_usd', 'Fees $'], ['avg_usd', 'Avg $'], ['best_usd', 'Best'], ['worst_usd', 'Worst'], ['stops', 'Stops'], ['targets', 'Targets'],
  ['time_exits', 'Time exits'], ['no_trade_days', 'No-trade days']];
const totCell = (k, v) => (k === 'win_pct' ? (N(v) == null ? '—' : `${f0(v)} %`) : k === 'net_inr' ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${Math.abs(Math.round(v)).toLocaleString('en-IN')}`}</span>
  : ['net_usd', 'avg_usd', 'best_usd', 'worst_usd'].includes(k) ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${f1(Math.abs(v))}`}</span>
    : k === 'fees_usd' ? (N(v) == null ? '—' : f1(v)) : f0(v));

function Book() {
  const [mode, setMode] = useState(() => { try { return localStorage.getItem('bp.ds.mode') || 'all'; } catch { return 'all'; } });
  const [days, setDays] = useState(30);
  const [tr, setTr] = useState(null);
  useEffect(() => {
    let alive = true;
    const get = () => api.dailyTrades(mode, days).then((x) => { if (alive) setTr(x); }).catch(() => { if (alive) setTr((o) => o || { rows: [], totals: {} }); });
    get();
    const t = setInterval(get, 30000);
    return () => { alive = false; clearInterval(t); };
  }, [mode, days]);
  const pick = (m) => { setMode(m); try { localStorage.setItem('bp.ds.mode', m); } catch { /* private mode */ } };
  const rows = tr?.rows || [];
  const T = tr?.totals || {};
  return <>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Results</b><span className="r"><Seg small opts={[[7, '7 d'], [30, '30 d'], [90, '90 d']]} v={days} set={setDays} /></span></div>
      <div className="pe-scroll"><table className="pe-t pe-tot"><thead><tr><th>Mode · {days} d</th>{TOT_COLS.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
        <tbody>{['all', 'paper', 'real'].map((m) => <tr key={m} className={m === mode ? 'on' : ''} onClick={() => pick(m)}>
          <td>{m === 'all' ? <b>All</b> : <ModeTag m={m} />}</td>{TOT_COLS.map(([k]) => <td key={k}>{totCell(k, T[m]?.[k])}</td>)}</tr>)}</tbody></table></div>
      <OpenNow t={T[mode]} what="leg" />
    </div>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Trades</b><span className="r"><span className="muted small">one row per day</span>
        <Seg small opts={[['all', 'all'], ['paper', 'paper'], ['real', 'real']]} v={mode} set={pick} />
        <a className="btn ghost small" href={api.dailyExportUrl(mode, days)}>CSV ⬇</a></span></div>
      <div className="pe-scroll"><table className="pe-t">
        <thead><tr><th>Day</th><th>Mode</th><th>Trend</th><th>Sold</th><th>Delta</th><th>Sold (IST)</th><th>Sell $</th><th>Bought back</th><th>Buy $</th><th>Why</th>
          <th>Fees $</th><th>P&amp;L $</th><th>P&amp;L ₹</th></tr></thead>
        <tbody>{rows.length ? rows.map((r, i) => {
          if (r.kind !== 'leg') return <tr key={`d${r.day}`}><td>{r.day_label}</td><td className="muted">—</td><td colSpan={11} className="pe-nt">{r.reason}</td></tr>;
          return <tr key={r.id ?? i}>
            <td>{r.day_label}</td><td><ModeTag m={r.mode} /></td><td>{r.trend || '—'}</td><td>{f0(r.strike)} {r.side === 'call' ? 'C' : 'P'}</td><td>{dl(r.delta_in)}</td>
            <td>{r.entry_label}</td><td>{f2(r.entry_px)}</td><td>{r.exit_label}</td><td>{f2(r.exit_px)}</td>
            <td>{r.why ? <span className={`pe-why ${WHY_BAD.has(r.why) ? 'bad' : ''}`}>{r.why}</span> : <span className="warn">open</span>}</td>
            <td>{N(r.fees_usd) == null ? '—' : f1(r.fees_usd)}</td>
            <td className={tone(r.pnl_usd)}>{N(r.pnl_usd) != null ? `${sg(r.pnl_usd)}${f2(Math.abs(r.pnl_usd))}`
              : N(r.open_pnl_usd) != null ? <span className="ss-live" title="live, before fees">open · {sg(r.open_pnl_usd)}{f2(Math.abs(r.open_pnl_usd))}</span> : '—'}</td>
            <td className={tone(r.pnl_inr)}>{N(r.pnl_inr) == null ? '—' : `${sg(r.pnl_inr)}${Math.abs(Math.round(r.pnl_inr)).toLocaleString('en-IN')}`}</td></tr>;
        }) : <tr><td colSpan={13} className="pe-nt">No legs, no-trade days or days off in the last {days} days.</td></tr>}</tbody></table></div>
      <div className="rnote">P&amp;L after fees · ₹ at the USD → ₹ setting · a no-trade day or a day off is its own row</div>
    </div>
  </>;
}

export default function DailySellerPage({ tabs }) {
  const [d, reload, loadErr] = useLiveOr('crypto_dailysell', api.getDaily, 5000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      const st = r?.state || r;
      if (st && st.switches) push('crypto_dailysell', st);
      reload(); setErr('');
      return true;
    } catch (e) { setErr(e.message); return false; } finally { setBusy(false); }
  };
  const sw = d?.switches || {};
  const keys = d?.keys || {};
  const legs = useMemo(() => (Array.isArray(d?.legs) ? d.legs : []), [d]);
  const R = d?.rules || {};
  const setSw = (name, on) => {
    if (name === 'real' && on && !window.confirm('Turn REAL on?\n\nThe next entry sells a real BTC option on Delta Exchange India with your API key, with the stop + target resting on Delta.')) return;
    if (name === 'kill' && on && !window.confirm('Kill switch: buy back the open leg now and block new entries until it is turned off?')) return;
    run(() => api.dailySwitch(name, on, name === 'real' && on));
  };
  const kill = () => { if (window.confirm('Kill: buy back the open leg now and block new entries until the kill switch is turned off?')) run(api.dailyKill); };
  const exitLeg = (p) => { if (window.confirm(`Exit ${p.label} now?\n\nBuys the leg back at the ask (the mark when there is no ask).`)) run(() => api.dailyExit(p.id)); };
  const moveSl = async (id, price) => {
    const r = await api.dailySl(id, price);
    if (r?.state?.switches) push('crypto_dailysell', r.state);
    reload();
    return r;
  };
  const chk = d?.check || {};
  return <div className="rd pe ss">
    {tabs}
    <h1 className="pe-h1">₿ BTC daily option seller · {R.ema_tf || '1h'} EMA {R.ema_len || 200} trend · sell 1 put or call{legs.length ? null : <> <GuideLink id="guide-dailysell" /></>}</h1>
    <div className="pe-chips">
      <span className="rchip"><ModeTag m={d?.mode} /> · real {sw.real ? 'on' : 'off'}</span>
      <span className="rchip">capital <b>{usd(R.capital_usd)}</b></span>
      <span className="rchip">BTC <b className="mono">{usd(d?.btc)}</b> · Delta India</span>
      <span className="rchip">expiry <b>{d?.expiry_label || 'today 5:30 PM'}</b> · exit {d?.time_exit_label || '—'}</span>
      <span className="rchip">next check <b>{d?.next_check_label || '—'}</b> · in {d?.next_check_in || '—'}</span>
    </div>
    {!d && loadErr && <div className="rbanner warn">The Daily seller is not on this server yet ({loadErr}).</div>}
    {err && <div className="rbanner bad">{err}</div>}
    {d?.real_error && <div className="rbanner bad">Delta real: {d.real_error.reason} · {d.real_error.what === 'exit' ? 'buy-back not done' : 'paper used'} · {d.real_error.at_label}</div>}
    {(d?.sl_alerts || []).map((x) => <div key={x} className="rbanner bad">{x}</div>)}
    <div className="pe-grid">
      <div className="rpanel pe-p">
        <div className="ph"><b>Switches</b><span className="r">this strategy only</span></div>
        <div className="pe-r"><Switch on={!!sw.enabled} disabled={busy || !d} onChange={(x) => setSw('enabled', x)} /><b>Enabled</b><span className="k">checks {d?.window_label || '—'} IST</span></div>
        <div className="pe-r"><Switch on={!!sw.paper} disabled={busy || !d} onChange={(x) => setSw('paper', x)} /><b>Paper</b><span className="k">sell at bid · buy back at ask · mark checks every 5 s</span></div>
        <div className="pe-r"><Switch red on={!!sw.real} disabled={busy || !d || (!keys.ready && !sw.real)} onChange={(x) => setSw('real', x)}
          title={keys.ready ? 'confirm to turn on' : 'needs both keys in .env'} /><b>Real</b>
          <span className={`k ${keys.ready ? '' : 'warn'}`}>{keys.ready ? 'off by default · stop + target rest on Delta · confirm on' : 'needs DELTA_API_KEY / SECRET in .env · confirm on'}</span></div>
        <div className="pe-r"><Switch on={!!sw.telegram} disabled={busy || !d} onChange={(x) => setSw('telegram', x)} /><b>Telegram</b><span className="k">entry · exit · no-trade reason</span></div>
        <div className="pe-r"><Switch red on={!!sw.kill} disabled={busy || !d} onChange={(x) => setSw('kill', x)} /><b>Kill switch</b><span className="k">buys back the leg · no new entry</span>
          <button type="button" className="btn danger small" disabled={busy || !d} onClick={kill}>Kill</button></div>
        {d?.health?.line && <div className="rnote" style={{ overflowWrap: 'anywhere' }}>
          <span className={d.health.line.tone === 'red' ? 'down' : ''}>{d.health.line.text}</span>
          {d.health.line.detail ? <small> · last error: {d.health.line.detail}</small> : null}</div>}
      </div>
      <div className="rpanel pe-p">
        <div className="ph"><b>Today's check</b><span className="r">{chk.date_label || ''} · window {d?.window_label || ''}</span></div>
        {(chk.rows || []).map((x) => <div className={`pe-r v ${(x.label || '').length <= 6 ? 'ck' : ''}`} key={x.key}><span className="k">{x.label}</span><span className="mono">{x.value}</span><Tick ok={x.ok} /></div>)}
        {chk.decided ? <div className="rnote">{chk.decided.reason}</div>
          : <div className="rnote">{chk.note}{!sw.enabled ? ' · switched off: no check runs' : ''}{d?.market_label ? ` · values read ${d.market_label}` : ' · values appear once the strategy runs'}</div>}
      </div>
      <Rules d={d} busy={busy} save={(v) => run(() => api.dailyRules({ values: v }))} reset={() => run(() => api.dailyRules({ reset: true }))} />
    </div>
    {legs.length ? legs.map((p) => <LegCard key={p.id} p={p} busy={busy} onExit={() => exitLeg(p)} onSl={(x) => moveSl(p.id, x)} />)
      : <div className="rpanel pe-p"><div className="ph pe-gh"><b>Open leg</b><span className="r">none <GuideLink id="guide-dailysell" /></span></div>
        <p className="muted small rempty">No leg open · {sw.enabled ? `the next check is at ${d?.next_check_label || '—'}` : 'switch Enabled on to sell in the window'}.</p></div>}
    <Book />
  </div>;
}
