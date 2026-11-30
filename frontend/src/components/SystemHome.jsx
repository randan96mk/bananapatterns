import React, { useEffect, useState } from 'react';
import * as api from '../services/api';
import { useLive } from '../services/live';
import { THEMES, getMode, applyMode } from '../theme';
import { ampm, clock, stamp } from '../timefmt';
import { inr } from '../fmt';
import { Head, Chip, Panel, KV, Seg, Switch } from './ui2';

// ⚙️ System › Connections: Kite (login and market data only), real orders, Telegram, the evening job, the live
// feed, and the theme — one panel each with a status dot, a one-line state and a few facts. Details live on the
// other System pages.
const Dot = ({ ok, warn }) => <i style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 4, marginRight: 7, verticalAlign: 1,
  background: ok == null ? 'var(--muted)' : ok ? 'var(--ok)' : warn ? 'var(--warn)' : 'var(--bad)' }} />;
const Conn = ({ title, ok, warn, state, pairs, children }) => (
  <Panel title={<><Dot ok={ok} warn={warn} />{title}</>} right={<span className={ok === false && !warn ? 'down' : ''}>{state}</span>}>
    <KV pairs={pairs} />
    <div style={{ padding: '8px 14px', display: 'flex', gap: 6, flexWrap: 'wrap' }}>{children}</div>
  </Panel>);

// 🚀 Auto-deploy: the server's timer pulls main every 2 min (deploy/auto_update.sh). Every line and number comes from
// GET /api/deploy; the switches and the hold window save through PUT /api/deploy/settings.
function DeployCard() {
  const [d, setD] = useState(null);
  const [msg, setMsg] = useState('');
  const [hold, setHold] = useState(null);                       // the two time inputs while being edited
  const load = () => api.getDeploy().then((x) => { setD(x); setMsg(''); }).catch((e) => setMsg(e.message));
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, []);
  const save = (body) => api.putDeploySettings(body).then((x) => { setD(x); setHold(null); setMsg('saved'); }).catch((e) => setMsg(e.message));
  const s = d?.settings || {};
  const h = hold || { hold_from: s.hold_from || '', hold_to: s.hold_to || '' };
  const changed = hold && (hold.hold_from !== s.hold_from || hold.hold_to !== s.hold_to);
  const ev = d?.events || [];
  return <Panel className="dp-card" title={<><Dot ok={d ? d.tone === 'ok' : null} warn={d?.tone === 'warn'} />🚀 Auto-deploy</>}
    right={<span className={d?.tone === 'bad' ? 'down' : ''}>{d ? d.label : '…'}</span>}>
    <div className="dp-lines">
      {(d?.lines || ['…']).map((l, i) => <div key={i}>{l}</div>)}
      {d?.timer_note && <div className="dp-warn">{d.timer_note}</div>}
    </div>
    <div className="dp-ctl">
      <Switch on={!!s.auto} label="auto-deploy" disabled={!d} onChange={(v) => save({ auto: v })} />
      <Switch on={!!s.telegram} label="Telegram lines" disabled={!d} onChange={(v) => save({ telegram: v })} />
      <span className="dp-hold">hold
        <input type="time" aria-label="hold from" value={h.hold_from} disabled={!d} onChange={(e) => setHold({ ...h, hold_from: e.target.value })} />
        <span>to</span>
        <input type="time" aria-label="hold to" value={h.hold_to} disabled={!d} onChange={(e) => setHold({ ...h, hold_to: e.target.value })} />
        {changed && <button className="btn small" onClick={() => save(h)}>Save</button>}
      </span>
    </div>
    <div className="rnote">{d ? `${d.hold} · "${s.force_marker}" in the commit message deploys at once · .env / compose changes: ./docker.sh update by hand` : ''}{msg ? ` · ${msg}` : ''}</div>
    <details className="fold dp-ev"><summary>events · {ev.length}</summary>
      {ev.length ? ev.map((e) => <div key={e.seq} className="dp-row"><span>{e.at}</span><b>{e.state.replace('_', ' ')}</b><span className="dp-sha">{e.sha}</span><span className="dp-t">{e.text}</span></div>)
        : <div className="dp-row"><span>no events yet</span></div>}
    </details>
  </Panel>;
}

export default function SystemHome({ onGo, onKite }) {
  const kite = useLive('kite');
  const sch = useLive('schedule');
  const [real, setReal] = useState(null);
  const [tg, setTg] = useState(null);
  const [h, setH] = useState(null);
  const [mode, setMode] = useState(getMode);
  useEffect(() => {
    api.getReal().then(setReal).catch(() => {}); api.alertsStatus().then(setTg).catch(() => {}); api.health().then(setH).catch(() => {});
  }, []);
  const eod = (sch?.jobs || []).find((j) => j.key === 'eod');
  const realOn = real ? real.token_set && real.enabled && !real.killed : null;
  return <div className="rd">
    <Head title="System · Connections">
      {h && <Chip c={h.red ? 'bad' : h.amber ? 'warn' : 'ok'}><Dot ok={!h.red} warn={!!h.amber} />{h.amber} amber · {h.red} red · checked {clock(h.at)}</Chip>}
      <Chip><Dot ok={!!kite?.has_token} />Kite <b>{kite?.has_token ? 'logged in' : 'log in needed'}</b></Chip>
    </Head>
    <div className="cols c3">
      <Conn title="Kite · login + market data" ok={kite ? !!kite.has_token : null} state={kite?.has_token ? 'logged in' : 'log in needed'}
        pairs={[['Session', kite?.has_token ? `to ${kite.expires_at ? clock(kite.expires_at) : '6:00 AM'}` : 'none'],
          ['Used for', 'prices · candles · feed'], ['Holdings · positions', 'never read']]}>
        <button className="btn" onClick={onKite}>{kite?.has_token ? 'Log in again' : 'Log in'}</button></Conn>
      <Conn title="Real orders" ok={realOn} state={real ? (real.killed ? 'kill switch ON' : real.enabled ? 'sending orders' : 'off') : '…'}
        pairs={real ? [['Strategy', real.variant === 'E' ? 'E+' : real.variant], ['Capital', inr(real.settings?.capital || 0)],
          ['Orders', `${ampm(real.settings?.send_time)} – ${ampm(real.settings?.send_until)}`], ['Token', real.token_set ? 'set' : 'missing']] : [['Status', '…']]}>
        <button className="btn ghost" onClick={() => onGo('real')}>Open Real</button></Conn>
      <Conn title="Telegram" ok={tg ? !!(tg.ready && tg.enabled) : null} warn={tg?.ready && !tg.enabled}
        state={tg ? (tg.ready ? (tg.enabled ? 'on' : 'paused') : 'not set up') : '…'}
        pairs={tg ? [['Alerts', tg.enabled ? 'on' : 'off'], ['Scheduler', tg.scheduler_running ? 'running' : 'stopped'],
          ['Today', tg.trading_day ? 'trading day' : tg.holiday_today ? `holiday · ${tg.holiday_today.length > 22 ? tg.holiday_today.slice(0, 21).trim() + '…' : tg.holiday_today}` : 'weekend · no trading']] : [['Status', '…']]}>
        <button className="btn ghost" onClick={() => onGo('alerts')}>Alerts & schedule</button></Conn>
      <Conn title="Evening sync + scan" ok={!eod?.last || eod.last.status === 'ok'} state={eod?.last ? (eod.last.status === 'ok' ? 'ok' : eod.last.status) : 'not run yet'}
        pairs={[['Last run', eod?.last?.at ? stamp(eod.last.at) : 'never'], ['Next', eod?.at ? stamp(eod.at) : '—'],
          ['Does', 'candles · scans · orders']]}>
        <button className="btn ghost" onClick={() => onGo('data')}>Data</button></Conn>
      <DeployCard />
      <Conn title="Appearance" ok state={THEMES[mode]?.[0]}
        pairs={[['Theme', THEMES[mode]?.[0]], ['Auto', 'follows the device'], ['Times', '12-hour IST']]}>
        <Seg opts={Object.entries(THEMES).map(([id, [label]]) => [id, label])} v={mode} set={(id) => { setMode(id); applyMode(id); }} /></Conn>
    </div>
  </div>;
}
