import React, { useEffect, useMemo, useState } from 'react';
import * as api from '../services/api';
import { useLiveOr, push } from '../services/live';
import { Switch, Seg } from './ui2';
import { SlBox, LegBar, GuideLink, OpenNow } from './PeBuyerPage';

// ₿ BTC · Strangle seller: one call + one put sold each night (21:30–21:45 IST) on Delta Exchange India, the next daily
// expiry, the highest bid ≤ the premium cap per side; each leg has its own stop (× sell), target (% of sell) and time
// exit, and a night loss cap closes both. Reads GET /api/crypto/strangle/state (stream topic "crypto_strangle", a 5 s
// re-read when the stream is quiet) and /strangle/trades (mode / period, totals per mode); the switches, the rules, a leg's
// "Exit now…", "Kill" and a REAL leg's SL move go through PUT /strangle/switch, PUT /strangle/rules, POST /strangle/exit,
// POST /strangle/kill and PUT /strangle/sl. Every number comes from the server; the page only formats (12-hour IST labels
// are the server's).

const N = (v) => (v == null || v === '' || Number.isNaN(+v) ? null : +v);
const f0 = (v) => (N(v) == null ? '—' : Math.round(+v).toLocaleString('en-US'));
const f1 = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
const px = (v) => (N(v) == null ? '—' : (+v).toLocaleString('en-US', { maximumFractionDigits: 2 }));
const sg = (v) => (+v > 0 ? '+' : +v < 0 ? '−' : '');
const usd = (v, sign = false, dp = 0) => (N(v) == null ? '—' : `${sign ? sg(v) : +v < 0 ? '−' : ''}$${Math.abs(+v).toLocaleString('en-US', { minimumFractionDigits: dp, maximumFractionDigits: dp })}`);
const inr = (v) => (N(v) == null ? '—' : `${sg(v)}₹${Math.abs(Math.round(+v)).toLocaleString('en-IN')}`);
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
  const days = Array.isArray(v.days) ? v.days : [];
  const go = async () => { if (await save(v)) setDirty(false); };
  const back = async () => { if (window.confirm('Reset every Strangle seller rule to its default?') && await reset()) setDirty(false); };
  return <div className="rpanel pe-p">
    <div className="ph"><b>Rules</b><span className="r">edit here · Save · used from the next entry</span></div>
    <div className="pe-r"><span className="k">Entry window (IST)</span>{inp('win_start')}<span className="muted">–</span>{inp('win_end')}</div>
    <div className="pe-r"><span className="k">Premium cap per leg ($, per BTC)</span>$ {inp('premium_cap')}</div>
    <div className="pe-r"><span className="k">Stop · option reaches × sell</span>{inp('stop_mult')} ×</div>
    <div className="pe-r"><span className="k">Target · option falls to % of sell</span>{inp('target_pct')} %</div>
    <div className="pe-r"><span className="k">Time exit (IST, next day)</span>{inp('time_exit')}</div>
    <div className="pe-r"><span className="k">Size per leg (contracts · 1000 = 1 BTC)</span>{inp('size')}</div>
    <div className="pe-r"><span className="k">Night loss cap · both legs ($, 0 = off)</span>$ {inp('loss_cap_usd')}</div>
    <div className="pe-r"><span className="k">Trades per side per night</span>{inp('max_per_side')}</div>
    <div className="pe-r pe-days"><span className="k">Entry days (evening)</span><span className="pe-dsw">{(d?.days || []).map((n, i) => (
      <span key={n}><Switch on={!!days[i]} onChange={(x) => set('days', days.map((y, j) => (j === i ? x : y)))} title={n} /><small>{n}</small></span>))}</span></div>
    <div className="pe-r"><span className="k">Capital ($) · USD → ₹</span>{inp('capital_usd')}{inp('usd_inr')}</div>
    <div className="pe-r"><span className="k" />
      <button type="button" className="btn small" disabled={busy || !dirty} onClick={go}>Save</button>
      <button type="button" className="btn ghost small" disabled={busy} onClick={back}>Reset</button></div>
  </div>;
}

function LegCard({ p, busy, onExit, onSl }) {
  const profit = N(p.mark) != null && +p.mark < +p.entry_px;       // a short leg gains as the option falls
  const vs = N(p.strike_vs_btc_pct) == null ? '—'
    : <><span className="ln">{(+p.strike_vs_btc_pct).toFixed(1)} % {p.strike_side} BTC {f0(p.btc_in)} (at entry)</span><span className="ln">BTC now {f0(p.btc_now)}</span></>;
  return <div className="ss-leg">
    <div className="pe-r"><b>{p.label}</b><span className="k">sold {p.entered_label} @ {usd(p.entry_px, false, 2)} ({p.mode === 'real' ? 'fill' : 'bid'})</span>
      <button type="button" className="btn ghost small" disabled={busy} onClick={onExit}>Exit now…</button></div>
    {p.exit_error && <div className="rbanner bad">Buy-back failed on Delta: {p.exit_error} · the leg is still open · “Exit now…” tries again</div>}
    {p.sl_alert && <div className="rbanner bad">{p.sl_alert}</div>}
    <div className="pe-r v"><span className="k">Strike vs BTC</span><span className="mono l2">{vs}</span></div>
    <div className="pe-r v"><span className="k">Sold · now (mark)</span><span className="mono">{usd(p.entry_px, false, 2)} · {usd(p.mark, false, 2)}</span></div>
    <div className="pe-r v"><span className="k">Premium kept</span><span className={`mono ${tone(p.kept_pct)}`}>{N(p.kept_pct) == null ? '—' : `${f0(p.kept_pct)} % of ${usd(p.entry_px, false, 2)}`}
      {N(p.kept_target_pct) != null && ` · target at ${f0(p.kept_target_pct)} %`}</span></div>
    <div className="pe-r v"><span className="k">Stop away</span><span className="mono">{N(p.stop_away_usd) == null ? '—' : `${usd(p.stop_away_usd, false, 2)} (${sg(p.stop_away_pct)}${f0(Math.abs(p.stop_away_pct))} %)`}</span></div>
    <div className="pe-r v"><span className="k">Stop {px(p.stop_mult)}× · target {px(p.target_pct)} %</span>
      <span className="mono"><span className="down">{usd(p.stop_px, false, 2)}</span> · <span className="up">{usd(p.target_px, false, 2)}</span></span></div>
    <div className="pe-r v"><span className="k">P&amp;L · fees</span><b className={`mono ${tone(p.pnl_usd)}`}>{usd(p.pnl_usd, true, 1)} · {inr(p.pnl_inr)} · fees {usd(p.fees_so_far, false, 1)}</b></div>
    <LegBar title="target · now · sold · stop" good={profit} seg={[p.entry_px, p.mark]}
      marks={[{ k: 't', v: p.target_px, l: `target $${px(p.target_px)}`, c: 'var(--ok)' },
        { k: 's', v: p.entry_px, l: `sold $${px(p.entry_px)}`, c: 'var(--text)', rows: ['a0', 'a1', 'b1'] },
        { k: 'n', v: p.mark, l: `now $${px(p.mark)}`, c: 'var(--blue)' },
        { k: 'x', v: p.stop_px, l: `stop $${px(p.stop_px)}`, c: 'var(--bad)' }]} />
    <SlBox p={p} busy={busy} onSave={onSl} />
  </div>;
}

function NightBox({ n }) {
  return <div className="ss-leg">
    <div className="pe-r v"><span className="k">Night P&amp;L (both legs, after fees)</span><b className={`mono ${tone(n.net_usd)}`}>{usd(n.net_usd, true, 1)} · {inr(n.net_inr)}</b></div>
    <div className="pe-r v"><span className="k">Premium collected</span><span className="mono">{usd(n.premium_usd, false, 2)}</span></div>
    <div className="pe-r v"><span className="k">If both hit target</span><span className={`mono ${tone(n.target_net_usd)}`}>{usd(n.target_net_usd, true, 1)} after fees</span></div>
    <div className="pe-r v"><span className="k">Night loss cap · both legs close at it</span><span className="mono">{N(n.cap_usd) ? `${usd(Math.min(0, n.net_usd), true)} of ${usd(n.cap_usd)}` : 'off'}</span></div>
    <div className="pe-r v"><span className="k">Time exit</span><span className="mono">{n.time_exit_label} · in {n.time_exit_in}</span></div>
  </div>;
}

const TOT_COLS = [['nights', 'Nights'], ['legs', 'Legs'], ['won', 'Won'], ['lost', 'Lost'], ['win_pct', 'Win %'], ['net_usd', 'Net $'], ['net_inr', 'Net ₹'],
  ['fees_usd', 'Fees $'], ['avg_usd', 'Avg / leg $'], ['best_usd', 'Best'], ['worst_usd', 'Worst'], ['stops', 'Stops'], ['targets', 'Targets'],
  ['time_exits', 'Time exits'], ['cap_hits', 'Cap hits']];
const totCell = (k, v) => (k === 'win_pct' ? (N(v) == null ? '—' : `${f0(v)} %`) : k === 'net_inr' ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${Math.abs(Math.round(v)).toLocaleString('en-IN')}`}</span>
  : ['net_usd', 'avg_usd', 'best_usd', 'worst_usd'].includes(k) ? <span className={tone(v)}>{N(v) == null ? '—' : `${sg(v)}${f1(Math.abs(v))}`}</span>
    : k === 'fees_usd' ? (N(v) == null ? '—' : f1(v)) : f0(v));

function Book() {
  const [mode, setMode] = useState(() => { try { return localStorage.getItem('bp.ss.mode') || 'all'; } catch { return 'all'; } });
  const [days, setDays] = useState(30);
  const [tr, setTr] = useState(null);
  useEffect(() => {
    let alive = true;
    const get = () => api.strangleTrades(mode, days).then((x) => { if (alive) setTr(x); }).catch(() => { if (alive) setTr((o) => o || { rows: [], totals: {} }); });
    get();
    const t = setInterval(get, 30000);
    return () => { alive = false; clearInterval(t); };
  }, [mode, days]);
  const pick = (m) => { setMode(m); try { localStorage.setItem('bp.ss.mode', m); } catch { /* private mode */ } };
  const rows = tr?.rows || [];
  const T = tr?.totals || {};
  let prev = null;
  return <>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Results</b><span className="r"><Seg small opts={[[7, '7 d'], [30, '30 d'], [90, '90 d']]} v={days} set={setDays} /></span></div>
      <div className="pe-scroll"><table className="pe-t pe-tot"><thead><tr><th>Mode · {days} d</th>{TOT_COLS.map(([k, l]) => <th key={k}>{l}</th>)}</tr></thead>
        <tbody>{['all', 'paper', 'real'].map((m) => <tr key={m} className={m === mode ? 'on' : ''} onClick={() => pick(m)}>
          <td>{m === 'all' ? <b>All</b> : <ModeTag m={m} />}</td>{TOT_COLS.map(([k]) => <td key={k}>{totCell(k, T[m]?.[k])}</td>)}</tr>)}</tbody></table></div>
      <OpenNow t={T[mode]} what="leg" />
    </div>
    <div className="rpanel pe-p">
      <div className="ph pe-th"><b>Trades</b><span className="r"><span className="muted small">one row per leg · by night</span>
        <Seg small opts={[['all', 'all'], ['paper', 'paper'], ['real', 'real']]} v={mode} set={pick} />
        <a className="btn ghost small" href={api.strangleExportUrl(mode, days)}>CSV ⬇</a></span></div>
      <div className="pe-scroll"><table className="pe-t">
        <thead><tr><th>Night</th><th>Mode</th><th>Leg</th><th>Strike</th><th>Sold (IST)</th><th>Sell $</th><th>BTC in</th><th>Bought back</th><th>Buy $</th><th>Why</th>
          <th>BTC out</th><th>Fees $</th><th>P&amp;L $</th><th>P&amp;L ₹</th></tr></thead>
        <tbody>{rows.length ? rows.map((r, i) => {
          const grp = r.night !== prev ? 'ss-grp' : '';
          prev = r.night;
          if (r.kind === 'off') return <tr key={`o${r.night}`} className={grp}><td>{r.night_label}</td><td className="muted">—</td><td colSpan={12} className="pe-nt">{r.reason}</td></tr>;
          if (r.kind === 'skipped') return <tr key={`s${r.night}${r.side}`} className={grp}><td>{r.night_label}</td><td><ModeTag m={r.mode} /></td><td>{(r.side || '').toUpperCase()}</td><td colSpan={11} className="pe-nt">{r.reason}</td></tr>;
          return <tr key={r.id ?? i} className={grp}>
            <td>{r.night_label}</td><td><ModeTag m={r.mode} /></td><td>{(r.side || '').toUpperCase()}</td><td>{f0(r.strike)}</td><td>{r.entry_label}</td><td>{px(r.entry_px)}</td>
            <td>{f0(r.btc_in)}</td><td>{r.exit_label}</td><td>{px(r.exit_px)}</td>
            <td>{r.why ? <span className={`pe-why ${WHY_BAD.has(r.why) ? 'bad' : ''}`}>{r.why}</span> : <span className="warn">open</span>}</td>
            <td>{f0(r.btc_out)}</td><td>{N(r.fees_usd) == null ? '—' : f1(r.fees_usd)}</td>
            <td className={tone(r.pnl_usd)}>{N(r.pnl_usd) != null ? `${sg(r.pnl_usd)}${f1(Math.abs(r.pnl_usd))}`
              : N(r.open_pnl_usd) != null ? <span className="ss-live" title="live, before fees">open · {sg(r.open_pnl_usd)}${f1(Math.abs(r.open_pnl_usd))}</span> : '—'}</td>
            <td className={tone(r.pnl_inr)}>{N(r.pnl_inr) == null ? '—' : `${sg(r.pnl_inr)}${Math.abs(Math.round(r.pnl_inr)).toLocaleString('en-IN')}`}</td></tr>;
        }) : <tr><td colSpan={14} className="pe-nt">No legs, skipped sides or days off in the last {days} days.</td></tr>}</tbody></table></div>
      <div className="rnote">P&amp;L after fees · ₹ at the USD → ₹ setting · a skipped side or a day off is its own row</div>
    </div>
  </>;
}

export default function StrangleSellerPage({ tabs }) {
  const [d, reload, loadErr] = useLiveOr('crypto_strangle', api.getStrangle, 5000);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      const st = r?.state || r;
      if (st && st.switches) push('crypto_strangle', st);
      reload(); setErr('');
      return true;
    } catch (e) { setErr(e.message); return false; } finally { setBusy(false); }
  };
  const sw = d?.switches || {};
  const keys = d?.keys || {};
  const legs = useMemo(() => (Array.isArray(d?.legs) ? d.legs : []), [d]);
  const nights = Array.isArray(d?.nights) ? d.nights : [];
  const R = d?.rules || {};
  const cap = usd(R.premium_cap);
  const setSw = (name, on) => {
    if (name === 'real' && on && !window.confirm('Turn REAL on?\n\nThe next entry sells real options on Delta Exchange India with your API key, with the stop + target resting on Delta.')) return;
    if (name === 'kill' && on && !window.confirm('Kill switch: buy back every open leg now and block new entries until it is turned off?')) return;
    run(() => api.strangleSwitch(name, on, name === 'real' && on));
  };
  const kill = () => { if (window.confirm('Kill: buy back every open leg now and block new entries until the kill switch is turned off?')) run(api.strangleKill); };
  const exitLeg = (p) => { if (window.confirm(`Exit ${p.label} now?\n\nBuys this leg back at the ask (the mark when there is no ask). The other leg stays.`)) run(() => api.strangleExit(p.id)); };
  const moveSl = async (id, price) => {
    const r = await api.strangleSl(id, price);
    if (r?.state?.switches) push('crypto_strangle', r.state);
    reload();
    return r;
  };
  const chk = d?.check || {};
  const modes = [...new Set(legs.map((p) => p.mode))];
  return <div className="rd pe ss">
    {tabs}
    <h1 className="pe-h1">₿ BTC overnight short strangle · sell call + put ≤ {cap} · per-leg stops{legs.length ? null : <> <GuideLink id="guide-strangle" /></>}</h1>
    <div className="pe-chips">
      <span className="rchip"><ModeTag m={d?.mode} /> · real {sw.real ? 'on' : 'off'}</span>
      <span className="rchip">capital <b>{usd(R.capital_usd)}</b></span>
      <span className="rchip">BTC <b className="mono">{usd(d?.btc)}</b> · Delta India</span>
      <span className="rchip">next entry <b>{d?.next_entry_label || '—'}</b> · in {d?.next_entry_in || '—'}</span>
      <span className="rchip">expiry {d?.expiry_label || '5:30 PM tomorrow'} · exit {d?.time_exit_label || '—'}</span>
    </div>
    {!d && loadErr && <div className="rbanner warn">The Strangle seller is not on this server yet ({loadErr}).</div>}
    {err && <div className="rbanner bad">{err}</div>}
    {d?.real_error && <div className="rbanner bad">Delta real: {d.real_error.reason} · {d.real_error.what === 'exit' ? 'buy-back not done' : 'paper used'} · {d.real_error.at_label}</div>}
    {(d?.sl_alerts || []).map((x) => <div key={x} className="rbanner bad">{x}</div>)}
    <div className="pe-grid">
      <div className="rpanel pe-p">
        <div className="ph"><b>Switches</b><span className="r">this strategy only</span></div>
        <div className="pe-r"><Switch on={!!sw.enabled} disabled={busy || !d} onChange={(x) => setSw('enabled', x)} /><b>Enabled</b><span className="k">enters {d?.window_label || '—'} IST</span></div>
        <div className="pe-r"><Switch on={!!sw.paper} disabled={busy || !d} onChange={(x) => setSw('paper', x)} /><b>Paper</b><span className="k">sell at bid · buy back at ask · mark checks every 5 s</span></div>
        <div className="pe-r"><Switch red on={!!sw.real} disabled={busy || !d || (!keys.ready && !sw.real)} onChange={(x) => setSw('real', x)}
          title={keys.ready ? 'confirm to turn on' : 'needs both keys in .env'} /><b>Real</b>
          <span className={`k ${keys.ready ? '' : 'warn'}`}>{keys.ready ? 'off by default · Delta keys set · confirm on' : 'needs DELTA_API_KEY / SECRET in .env · confirm on'}</span></div>
        <div className="pe-r"><Switch on={!!sw.telegram} disabled={busy || !d} onChange={(x) => setSw('telegram', x)} /><b>Telegram</b><span className="k">each leg in / out · night summary</span></div>
        <div className="pe-r"><Switch red on={!!sw.kill} disabled={busy || !d} onChange={(x) => setSw('kill', x)} /><b>Kill switch</b><span className="k">buys back both legs · no new entries</span>
          <button type="button" className="btn danger small" disabled={busy || !d} onClick={kill}>Kill</button></div>
        {d?.health?.line && <div className="rnote" style={{ overflowWrap: 'anywhere' }}>
          <span className={d.health.line.tone === 'red' ? 'down' : ''}>{d.health.line.text}</span>
          {d.health.line.detail ? <small> · last error: {d.health.line.detail}</small> : null}</div>}
      </div>
      <div className="rpanel pe-p">
        <div className="ph"><b>Tonight's check</b><span className="r">{chk.date_label || ''} · window {d?.window_label || ''}</span></div>
        {(chk.rows || []).map((x) => <div className={`pe-r v ${(x.label || '').length <= 6 ? 'ck' : ''}`} key={x.key}><span className="k">{x.label}</span><span className="mono">{x.value}</span><Tick ok={x.ok} /></div>)}
        <div className="rnote">{chk.note}{!sw.enabled ? ' · switched off: no entry runs' : ''}{d?.market_label ? ` · quotes read ${d.market_label}` : ' · quotes appear once the strategy runs'}</div>
      </div>
      <Rules d={d} busy={busy} save={(v) => run(() => api.strangleRules({ values: v }))} reset={() => run(() => api.strangleRules({ reset: true }))} />
    </div>
    {legs.length ? <div className="rpanel pe-p">
      <div className="ph pe-gh"><b>Open legs · {modes.join(' + ') || 'paper'}</b><span className="r">entered {legs[0].entered_full} · expiry {legs[0].expiry_label} <GuideLink id="guide-strangle" /></span></div>
      <div className="ss-legs">
        {legs.map((p) => <LegCard key={p.id} p={p} busy={busy} onExit={() => exitLeg(p)} onSl={(x) => moveSl(p.id, x)} />)}
        {nights.map((n) => <NightBox key={n.night} n={n} />)}
      </div>
    </div>
      : <div className="rpanel pe-p"><div className="ph pe-gh"><b>Open legs</b><span className="r">none <GuideLink id="guide-strangle" /></span></div>
        <p className="muted small rempty">No leg open · {sw.enabled ? `the next entry is at ${d?.next_entry_label || '—'}` : 'switch Enabled on to sell in the window'}.</p></div>}
    <Book />
  </div>;
}
