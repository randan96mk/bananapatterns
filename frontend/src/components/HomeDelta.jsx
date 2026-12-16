import React from 'react';
import * as api from '../services/api';
import { useLiveOr } from '../services/live';
import { cls } from '../fmt';

// 🏠 Home · "₿ Delta · REAL · running": one full-width card listing every REAL position the four Delta strategies (PE buyer,
// Strangle seller, Gold breakout, Daily seller) hold open right now. Shown ONLY while at least one is open; paper never
// appears. Each row opens its BTC sub-tab; the stop tag is green when the stop rests on Delta, red when the app is watching
// it. No buttons: exits and kill switches stay on each tab. Data: GET /api/crypto/real_open (stream topic
// `crypto_real_open`), read-only, no Delta call.

const usd = (v) => (v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : ''}$${Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`);
const rupee = (v) => (v == null ? '—' : `${v > 0 ? '+' : v < 0 ? '−' : ''}₹${Math.abs(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`);

export default function HomeDelta() {
  const [d] = useLiveOr('crypto_real_open', api.getCryptoRealOpen, 15000);
  if (!d || d.error || !(d.count > 0)) return null;
  const rows = d.rows || [];
  const unpriced = d.count - (d.priced ?? d.count);
  return <div className="rpanel hdelta" id="home-delta">
    <div className="hd-hd">
      <span className="hd-l"><span className="hd-lab">₿ Delta · REAL · running</span> <b>{d.count} open</b> <span className="muted">· {d.strategies} strateg{d.strategies === 1 ? 'y' : 'ies'}</span></span>
      <span className="hd-r"><span className="muted">open P&amp;L after fees</span> <b className={`mono ${cls(d.pnl_usd)}`}>{usd(d.pnl_usd)} · {rupee(d.pnl_inr)}</b>
        {unpriced > 0 && <span className="muted"> · {unpriced} not priced yet</span>}</span>
    </div>
    <div className="hd-rows">{rows.map((r) => <div key={`${r.key}-${r.id}`} className="hd-row">
      <a className="hd-n" href={r.href} onClick={() => window.scrollTo(0, 0)} title={`open ${r.label} (Strategies › ₿ BTC patterns)`}><b>{r.label} ›</b></a>
      <span className="hd-i mono" title={r.instrument}>{r.instrument}</span>
      <span className={`hd-p mono ${cls(r.pnl_usd)}`} title={r.pnl_inr != null ? `${usd(r.pnl_usd)} · ${rupee(r.pnl_inr)} after the fees paid so far` : 'no mark yet'}>{usd(r.pnl_usd)}</span>
      <span className="hd-s"><span className={`hd-tag ${r.on_delta ? 'ok' : 'bad'}`} title={r.on_delta ? 'the stop is resting on Delta' : 'the stop is NOT on Delta: the app is watching it'}>{r.stop_text}</span></span>
      <span className="hd-t muted" title={r.target_text}>{r.target_text}</span>
      <span className="hd-x muted" title={`time exit ${r.time_exit_label} IST · ${r.time_left} left`}>exit {r.time_exit_label} · {r.time_left}</span>
    </div>)}</div>
    <div className="hd-foot muted">Each row opens its tab · red tag = the stop is not resting on Delta (app watching) · kill switches stay on each tab</div>
  </div>;
}
