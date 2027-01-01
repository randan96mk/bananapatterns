import React, { useCallback, useEffect, useState } from 'react';
import * as api from '../services/api';
import { ampm } from '../timefmt';

// 📘 "How each strategy works" (Strategies › All strategies, under the strategy cards): one <details> block per strategy,
// written from the live settings (GET /api/strategies/guide: the same values each strategy runs on), so the numbers here
// are the ones running. Every strategy MUST have a block here (id guide-<key>; CLAUDE.md, tests/test_strategy_guide.py).
// A tab's "📘 How it works" link goes to #/strategies/strategies/guide-<key>: that block opens and scrolls into view.

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const n = (v, dp = 0) => (v == null || Number.isNaN(+v) ? '—' : (+v).toLocaleString('en-US', { maximumFractionDigits: dp }));
const usd = (v) => (v == null ? '—' : `$${n(v, 2)}`);
const inr = (v) => (v == null ? '—' : `₹${Math.round(+v).toLocaleString('en-IN')}`);
const win = (a, b) => {
  const x = ampm(a), y = ampm(b);
  return x.slice(-2) === y.slice(-2) ? `${x.slice(0, -3)}–${y}` : `${x}–${y}`;
};
const daysOn = (d) => {
  if (!Array.isArray(d)) return '—';
  const on = DAYS.filter((_, i) => d[i]), off = DAYS.filter((_, i) => !d[i]);
  return `${on.join(' ') || 'none'}${off.length ? ` (${off.join(', ')} off)` : ''}`;
};
const contracts = (s) => `${n(s)} contracts (${n(s / 1000, 3)} BTC)`;
const fees = (f) => (f ? `fees ${f.pct} % of notional (cap ${f.cap_pct} % of premium) + ${f.gst_pct} % GST` : 'fees as Delta charges');
const T = ({ c = '', children }) => <span className={`sg-tag ${c}`}>{children}</span>;
const deltaMode = (x) => (x?.switches?.real && x?.keys_ready ? 'REAL' : 'PAPER');

// Each block: id, chip name, title, where it trades (the summary's right side), the code file, the tab its values are
// edited on, and rows(d) → [label, text | [ordered items]] built from the live settings.
const BLOCKS = [
  {
    id: 'guide-breakout', key: 'breakout', chip: 'Trend Breakout', title: '📈 Trend Breakout', meta: 'NSE stocks · daily · swing',
    code: 'backend/engine/trend_breakout.py', tab: 'the Trend Breakout tab (Settings for Real)',
    tags: (x) => [<T key="p">PAPER</T>, x?.real?.enabled ? <T key="r">REAL</T> : <T key="r" c="g">real off</T>],
    rows: (x) => {
      const r = x?.rules || {}, rl = x?.real || {};
      return [
        ['In one line', `Every evening, buy the strongest Nifty 500 breakouts in an uptrend at the next open; a fixed stop, a late trail, out on a close under the ${r.exit_sma}-day average. No profit target.`],
        ['When it looks', 'After the close: the daily candles are updated, then the rules run on the day\'s close. Nothing is decided during the day.'],
        ['Market filter', `NIFTY 50 above its 200-day: all ${r.max_pos} slots · above the 50-day only: ${Math.floor((r.max_pos || 0) / 2)} slots · below the 50-day: no new buys (never sells)`],
        ['Stocks', `the top ${r.top} by 20-day turnover, priced ₹${n(r.min_price)} or more`],
        ['Entry — all true', [
          'close above the 50-, 150- and 200-day averages, in that order, the 200-day rising',
          'within 25 % of the 52-week high and 30 %+ above the 52-week low',
          `a close above the previous ${r.hi_window}-day high on at least ${r.vol_mult}× the 50-day volume`]],
        ['What it buys', `strongest 6-month return first, at the next day's open · each worth the account value ÷ ${r.max_pos} (whole shares)`],
        ['Exit — first hit', [
          `stop: ${r.stop_pct} % or ${r.atr_mult} × ATR(14) under the signal close, whichever is closer (a low through it = out)`,
          `late trail: once the best close is +${r.late_at} %, the stop rises to ${r.late_pct} % under the best close`,
          `a close under the ${r.exit_sma}-day average sells at the next open`]],
        ['Prices & costs', `delivery charges (STT, exchange, SEBI, GST, stamp, DP) + ${r.slippage_pct} % slippage per fill (${r.stress_slippage_pct} % in the stressed test)`],
        ['Real', rl.enabled ? `On · variant ${rl.variant} · orders by Tradetron webhook ${win(rl.send_time, rl.send_until)} · ${rl.max_buys_per_day} buys a day max · one order ≤ ${rl.max_order_pct} % of the account · stops checked every ${rl.stop_check_min} min · no order ever goes to Kite`
          : 'Off · when on, the orders go to Tradetron by webhook (never to Kite)'],
        ['Where to look', 'Strategies → Trend Breakout (backtest, scan, How it works) · Portfolio → Paper · swing / Real'],
      ];
    },
  },
  {
    id: 'guide-options', key: 'options', chip: 'NIFTY range breakout', title: '📦 NIFTY range breakout · buy CE / PE', meta: 'NIFTY weekly options · intraday',
    code: 'backend/options/rangebrk.py', tab: 'the 🧩 Options tab',
    tags: (x) => [x?.switches?.paper ? <T key="p">PAPER</T> : null, x?.switches?.real ? <T key="r" c="r">REAL · Kite</T> : <T key="r">real off</T>,
      x?.switches?.enabled ? <T key="e" c="g">enabled</T> : <T key="e" c="r">off</T>, x?.switches?.kill ? <T key="k" c="r">kill on</T> : null],
    rows: (x) => {
      const r = x?.rules;
      if (!r) return [];
      const days = (Array.isArray(r.days) ? r.days : []).concat([false, false]);
      return [
        ['In one line', `Yesterday's NIFTY high and low make today's range; the first ${r.candle_min}-minute close above it buys a call, below it a put; out on NIFTY +${n(r.target_pts)} / −${n(r.stop_pts)} points, the premium −${n(r.prem_stop_pts)} or ${ampm(r.time_exit)}.`],
        ['The range', [
          `at ${ampm(r.range_at)} the app saves the day's NIFTY high / low as the next trading day's range (no saved range: the previous daily candle)`,
          `you can change the high, the low or both on this tab or in Telegram (${ampm(r.alert_at)} alert: ✅ Keep · ⬆️ Edit high · ⬇️ Edit low · ⏸ Skip today; or type "high 25760", "low 25650", "range 25650 25760") · the last save wins`,
          `checks: low below high, each within ${n(r.sanity_pct, 1)} % of NIFTY · it locks at the first entry; every change is kept in the day's history`]],
        ['Gap range', r.gap_mode === 'off' || !r.gap_mode ? 'off · the saved range is always used, gap or not' : [
          `when NIFTY opens at least ${n(r.gap_min_pts)} pts past an edge of the saved range, the range moves to the side of the gap (${r.gap_mode === 'first5' ? 'the 9:15–9:20 high / low' : 'the nearest chart levels'}); smaller gaps and opens inside keep the saved range`,
          r.gap_mode === 'levels' ? `each side = the nearest level on that side of the open, ${n(r.gap_level_min)}–${n(r.gap_level_max)} pts away, from the last ${r.gap_lookback} sessions (${[['gap_lv_days', 'day highs / lows'], ['gap_lv_swings', '15-min swings'], ['gap_lv_close', "yesterday's close"], ['gap_lv_pivots', 'pivots R1 R2 S1 S2'], ['gap_lv_round', 'round 100s']].filter(([k]) => r[k]).map(([, v]) => v).join(', ') || 'no level types on'}) · none in that band: the first 5 minutes' high / low, or the open ± ${n(r.gap_fallback_pts)} when those are too close` : `each side = the 9:15–9:20 high / low (the open ± ${n(r.gap_fallback_pts)} when under ${n(r.gap_level_min)} pts away)`,
          `width kept ${n(r.gap_width_min)}–${n(r.gap_width_max)} pts: too wide → the far side is pulled in · too narrow → the next level out`,
          `timeline: ${r.gap_preopen ? "9:08 AM a proposal when Kite shows the pre-open price · " : ''}9:15 the open · ${ampm(r.gap_final_at)} final · first entry on a gap day from ${ampm(r.gap_entry_from)}${r.gap_ask ? ' and only after ✅ Use it (no answer: the saved range)' : ''} · Telegram at each step`,
          'your edits win: a side you set (tab or Telegram) is never moved · ↩ Keep saved range undoes the move for the day · both until the first entry']],
        ['When it looks', `from ${ampm(r.watch_from)} on CLOSED ${r.candle_min}-minute NIFTY candles (closes only, wicks never) · new entries until ${ampm(r.last_entry)} · days on: ${daysOn(days)} (NSE holidays off)`],
        ['Entry', ['close above the range high → buy the CE · close below the range low → buy the PE',
          `the strike whose delta is closest to ${n(r.delta, 2)} (CE) / −${n(r.delta, 2)} (PE) · ${r.expiry === 'next' ? 'next' : 'nearest'} weekly expiry · ${r.lots} lot${+r.lots === 1 ? '' : 's'}`,
          `entry 2 (${r.entries_day} a day max): only if entry 1 was STOPPED, after NIFTY closes back inside the range; then the next close outside it, either side`]],
        ['Exit — first hit', [`target: NIFTY ${n(r.target_pts)} pts your way from the entry candle's close`, `stop: NIFTY ${n(r.stop_pts)} pts against you`,
          `premium stop: the option ${n(r.prem_stop_pts)} pts under what was paid`, `time exit ${ampm(r.time_exit)}`, 'kill switch / Exit now', 'checked on every Kite stream tick of NIFTY and the option (a wick counts), plus a quote every ~30 s']],
        ['Done for the day', `after a target, a time exit, ${r.entries_day} entries, or ${ampm(r.last_entry)} with no entry (a no-trade day, recorded and sent)`],
        ['Prices & costs', 'Paper: bought at the ask, sold at the bid from Kite quotes · Real: Kite\'s average fill prices · P&L after brokerage, STT, exchange, GST and stamp'],
        ['Real (Kite)', [
          `${x.switches?.real ? 'ON' : 'Off'} · paper is the default · turning Real on needs a Kite login and typing REAL in the confirm; with it on every new entry goes to Kite (paper and real never share a trade)`,
          `entry: MARKET BUY of the picked option, ${n(x.kite?.lots_max ?? r.kite_lots_max)} lot${+(x.kite?.lots_max ?? r.kite_lots_max) === 1 ? '' : 's'} at most (min of lots and max lots on Kite) · product ${x.kite?.product || 'MIS'} · market protection ${n(x.kite?.market_protection ?? 5, 1)} % · tag bprange`,
          `on the fill: an SL SELL on Kite at the fill − ${n(r.prem_stop_pts)} (limit ${n(x.kite?.sl_buffer_pct ?? 1.5, 1)} % under the trigger) · refused → "No stop on Kite · app watching" and the app sells at that stop`,
          'NIFTY stop, NIFTY target, the time exit, kill and Exit now: the app cancels the SL, then sells at MARKET · the Kite SL filling on its own closes the trade as the premium stop',
          `guards for a new real entry: Kite logged in, market hours, kill off, enabled, the day on, not skipped, day loss cap ${+(x.kite?.day_loss_cap ?? r.day_loss_cap) > 0 ? `₹${n(x.kite?.day_loss_cap ?? r.day_loss_cap)} (realised real net today)` : 'off'}`,
          'if something fails: entry refused → no trade + Telegram with Kite\'s reason · exit refused → the SL goes back + Telegram "exit by hand" · logged out → no new entries, the stop stays on Kite · only the app\'s own tagged orders are read (never positions or holdings)',
          `real off again: no new Kite entries; an open real position keeps its Kite stop and is still managed · kill switch ${x.switches?.kill ? 'ON' : 'off'}`]],
        ['The chart', 'Under the open position: NIFTY 3-min candles with the range band, the entry, the red zone to the NIFTY stop and the green zone to the target; below it the option premium after the entry (bought, premium SL "· on Kite", ≈ the premium at the NIFTY target / stop) · a distance ladder on wide screens · after the day it stays as the replay · outside market hours (weekends, holidays, before 9:15 AM, from 3:30 PM) the range of the next trading day is drawn as a hatched band to the right, CE above the high, PE below the low'],
        ['Where to look', 'Strategies → 🧩 Options (range, check, position, chart, trades CSV with PAPER / REAL) · Home: the Options card says REAL and "SL on Kite ✓" / "No stop on Kite" · Telegram: the 9:15 AM range, entries, exits, every Kite order, no-trade days'],
      ];
    },
  },
  {
    id: 'guide-pebuy', key: 'pebuy', chip: 'BTC PE buyer', title: '₿ BTC PE buyer', meta: 'Delta India · BTC options · daily',
    code: 'backend/crypto/pebuy.py', tab: 'the PE buyer tab',
    tags: (x) => [<T key="m">{deltaMode(x)}</T>, x?.switches?.enabled ? <T key="e" c="g">enabled</T> : <T key="e" c="r">off</T>,
      x?.switches?.kill ? <T key="k" c="r">kill on</T> : null],
    rows: (x) => {
      const r = x?.rules;
      if (!r) return [];
      return [
        ['In one line', `Once a day, if BTC is trending down, buy one in-the-money put and hold it to a target, a stop or ${ampm(r.time_exit)} next day.`],
        ['Trades', `Buys puts only · ${contracts(r.size)} · ${r.max_open} open at a time · ${r.max_trades_day} trade${r.max_trades_day === 1 ? '' : 's'} a day · capital ${usd(r.capital_usd)}`],
        ['When it looks', `${win(r.win_start, r.win_end)} IST, every minute · days on: ${daysOn(r.days)} · the trading day runs 5:30 PM → 5:29 PM`],
        ['Entry — all true', [
          `BTC below EMA ${r.ema_fast_len} on the last closed ${r.ema_fast_tf} candle`,
          `BTC below EMA ${r.ema_slow_len} on the last closed ${r.ema_slow_tf} candle`,
          `no position open (max ${r.max_open}) · trades today < ${r.max_trades_day} · day switch on · kill switch off`]],
        ['What it buys', `The put on the next daily expiry (5:30 PM) with delta closest to ${r.target_delta} · refused when the premium is over the capital`],
        ['Exit — first hit', [`target: option +${r.target_pct} %`, `stop: option −${r.stop_pct} %`, `max loss: ${usd(r.max_loss_usd)} actual loss on the position`,
          `time: ${ampm(r.time_exit)} IST next day`, 'kill switch / Exit now']],
        ['Prices & costs', `Paper: ask in, bid out, checked on mark every 5 s + the 1-min mark high / low (a touch between checks exits at the level) · ${fees(x.fee)} · USD → ₹ ${r.usd_inr}`],
        ['Real', `${x.switches?.real ? 'On' : 'Off'} · needs the Delta keys in .env (${x.keys_ready ? 'set' : 'not set'}) + confirm · stop + target rest on Delta from entry (bracket, else standalone stop, else the app watches) · an entry error → that trade goes paper, red line + Telegram · backup: checked on Delta every minute (missing → re-placed + Telegram); price past the SL 10 s with the position still open → the app closes it`],
        ['Where to look', 'Strategies → ₿ BTC patterns → PE buyer (checklist, position, trades CSV) · Telegram: entry, exit, no-trade reason'],
      ];
    },
  },
  {
    id: 'guide-strangle', key: 'strangle', chip: 'BTC Strangle seller', title: '₿ BTC Strangle seller', meta: 'Delta India · BTC options · overnight',
    code: 'backend/crypto/strangle.py', tab: 'the Strangle seller tab',
    tags: (x) => [<T key="m">{deltaMode(x)}</T>, x?.switches?.enabled ? <T key="e" c="g">enabled</T> : <T key="e" c="r">off</T>,
      x?.switches?.kill ? <T key="k" c="r">kill on</T> : null],
    rows: (x) => {
      const r = x?.rules;
      if (!r) return [];
      return [
        ['In one line', `Each evening, sell one call and one put (each ≤ ${usd(r.premium_cap)} premium) on the next daily expiry, and let time decay work overnight.`],
        ['Trades', `Sells only · ${contracts(r.size)} per leg · ${r.max_per_side} trade${r.max_per_side === 1 ? '' : 's'} per side per night · no re-entry or adjusting after an exit · capital ${usd(r.capital_usd)}`],
        ['When it looks', `${win(r.win_start, r.win_end)} IST, every minute · evenings on: ${daysOn(r.days)}`],
        ['What it sells', `Per side, the strike with the highest bid ≤ ${usd(r.premium_cap)} on the nearest live expiry (5:30 PM IST next day). A side with none by the window's last minute is skipped.`],
        ['Exit — per leg', [`stop: option reaches ${r.stop_mult}× its sell price`, `target: option falls to ${r.target_pct} % of its sell price`,
          r.loss_cap_usd > 0 ? `night loss cap ${usd(r.loss_cap_usd)} (both legs, after fees): both legs close` : 'night loss cap off',
          `time: ${ampm(r.time_exit)} IST next day (the expiry as a last resort)`, 'kill switch / Exit now (one leg\'s exit never closes the other)']],
        ['Prices & costs', `Paper: sell at bid, buy back at ask (mark when no ask), checked on mark every 5 s + the 1-min mark high / low (a touch between checks exits at the level) · ${fees(x.fee)} · USD → ₹ ${r.usd_inr}`],
        ['Real', `${x.switches?.real ? 'On' : 'Off'} · needs the Delta keys in .env (${x.keys_ready ? 'set' : 'not set'}) + confirm · stop + target rest on Delta from entry (Delta-side bracket, else standalone stop orders) · if Delta refuses, the app watches and alerts · SL editable with "Update on Delta" · backup: checked on Delta every minute (missing → re-placed + Telegram); price past the SL 10 s with the position still open → the app closes it`],
        ['Where to look', 'Strategies → ₿ BTC patterns → Strangle seller · Telegram: each leg in / out, skipped sides, night summary'],
      ];
    },
  },
  {
    id: 'guide-goldbrk', key: 'goldbrk', chip: 'Gold breakout', title: '🥇 Gold morning range breakout', meta: 'Delta India · XAUT/USD perp · intraday',
    code: 'backend/crypto/goldbrk.py', tab: 'the Gold breakout tab',
    tags: (x) => [<T key="m">{deltaMode(x)}</T>, x?.switches?.enabled ? <T key="e" c="g">enabled</T> : <T key="e" c="r">off</T>,
      x?.switches?.kill ? <T key="k" c="r">kill on</T> : null],
    rows: (x) => {
      const r = x?.rules;
      if (!r) return [];
      const a = x.split?.a ?? Math.floor(r.size / 2), b = x.split?.b ?? r.size - a;
      return [
        ['In one line', `Mark the ${win(r.box_start, r.box_end)} IST range on XAUT, trade the first 30-minute close outside it, one trade a day in two units: A to a ${n(r.target_r, 1)}R target, B trailed.`],
        ['Trades', `${n(r.size)} contracts (${n(r.size * (x.contract || 0.001), 3)} XAUT) · A ${a} (target) · B ${b} (trail)${a ? '' : ' · A skipped (size 1)'} · one trade a day · capital ${usd(r.capital_usd)}`],
        ['When it looks', `box = the high / low of the ${win(r.box_start, r.box_end)} 30m candle(s) · signals only on the ${win(r.sig_first, r.sig_last)} closes · days on: ${daysOn(r.days)}`],
        ['The plan', [
          'a close above the box → LONG: trigger = that candle\'s high, structural stop = its low (a close below → SHORT, mirrored)',
          `entry level = trigger ± ${n(r.buffer_atr, 2)} × ATR(${r.atr_len}, 30m, Wilder) at that close`,
          'the same side again keeps the plan · the opposite side while unfilled flips it (a fresh validity)',
          `valid ${r.valid_candles} candle${r.valid_candles === 1 ? '' : 's'} (${n(r.valid_candles * 30)} min) · unfilled by then → no trade today`]],
        ['Risk', `R = |fill − structural stop|, capped at ${n(r.r_cap, 1)} points · the shared stop starts at fill ∓ R`],
        ['Exit — first hit', [`Unit A: take-profit at ${n(r.target_r, 1)}R`, `break-even: at +${n(r.be_r, 1)}R the stop moves to the fill`,
          `trail: from +${n(r.trail_r, 1)}R the stop follows the best price ∓ ${n(r.trail_atr, 1)} × the current ATR (only tighter, never under break-even)`,
          'the stop is shared: after A exits it covers B only', `time: ${ampm(r.time_exit)} IST the next day`, 'kill switch / Exit now (both units)']],
        ['Prices & costs', `Paper: market fills (ask in for a long, bid out), checked on the mark every 2 s · fees ${x.fee?.pct} % of notional + ${x.fee?.gst_pct} % GST per fill${x.fee?.verified ? '' : ' (unverified for XAUT)'} · USD → ₹ ${r.usd_inr}`],
        ['Real', `${x.switches?.real ? 'On' : 'Off'} · needs the Delta keys in .env (${x.keys_ready ? 'set' : 'not set'}) + confirm · the plan rests a stop entry with a bracket stop on Delta; A's take-profit as a reduce-only limit; every stop move edits it on Delta · if Delta refuses: attach → standalone stop → the app watches and alerts · backup: checked on Delta every minute (missing → re-placed + Telegram); price past the SL 10 s with the position still open → the app closes it`],
        ['Where to look', 'Strategies → ₿ BTC patterns → Gold breakout (day chart, plan, units, trades CSV) · Telegram: plan, entry, stop moves, exits'],
      ];
    },
  },
  {
    id: 'guide-dailysell', key: 'dailysell', chip: 'BTC Daily seller', title: '₿ BTC Daily option seller', meta: 'Delta India · BTC options · same day',
    code: 'backend/crypto/dailysell.py', tab: 'the Daily seller tab',
    tags: (x) => [<T key="m">{deltaMode(x)}</T>, x?.switches?.enabled ? <T key="e" c="g">enabled</T> : <T key="e" c="r">off</T>,
      x?.switches?.kill ? <T key="k" c="r">kill on</T> : null],
    rows: (x) => {
      const r = x?.rules;
      if (!r) return [];
      return [
        ['In one line', `Each afternoon, sell one BTC option expiring today (5:30 PM): a put when BTC is above its ${r.ema_tf} EMA ${r.ema_len}, a call when below.`],
        ['Trades', `Sells only · ${contracts(r.size)} · one leg a day, no re-entry · capital ${usd(r.capital_usd)}`],
        ['When it looks', `${win(r.win_start, r.win_end)} IST, every minute · days on: ${daysOn(r.days)}`],
        ['Entry — all true', [`BTC above EMA ${r.ema_len} on the last closed ${r.ema_tf} candle → sell a PUT · below → a CALL · exactly equal → no trade`,
          'no leg open · no trade yet today · day switch on · kill switch off']],
        ['What it sells', `The nearest live expiry (today 5:30 PM), the strike with |delta| nearest ${n(r.target_delta, 2)} but not above it · sold at the bid`],
        ['Exit — first hit', [`stop: option reaches ${n(r.stop_mult, 2)}× its sell price`, `target: option premium at or below ${usd(r.target_usd)} (per 1 BTC, not × size)`,
          `time: ${ampm(r.time_exit)} IST`, r.loss_cap_usd > 0 ? `day loss cap ${usd(r.loss_cap_usd)} (after fees)` : 'day loss cap off', 'kill switch / Exit now']],
        ['Prices & costs', `Paper: sell at bid, buy back at ask (mark when no ask), checked on mark every 5 s + the 1-min mark high / low (a touch between checks exits at the level) · ${fees(x.fee)} · USD → ₹ ${r.usd_inr}`],
        ['Real', `${x.switches?.real ? 'On' : 'Off'} · needs the Delta keys in .env (${x.keys_ready ? 'set' : 'not set'}) + confirm · stop + target rest on Delta from entry (bracket, else standalone stop orders) · if Delta refuses, the app watches and alerts · SL editable with "Update on Delta" · backup: checked on Delta every minute (missing → re-placed + Telegram); price past the SL 10 s with the position still open → the app closes it`],
        ['Where to look', 'Strategies → ₿ BTC patterns → Daily seller · Telegram: entry, exit, no-trade reason'],
      ];
    },
  },
  {
    id: 'guide-sweeps', key: 'sweeps', chip: 'BTC levels & sweeps', title: '₿ BTC levels & sweeps', meta: 'no orders',
    code: 'backend/crypto/signals.py · trigger.py · levels.py', tab: 'the levels & sweeps tab',
    tags: (c) => [<T key="a" c="g">alerts only</T>, c?.enabled ? <T key="e" c="g">feed on</T> : <T key="e" c="r">feed off</T>,
      c && !c.sweep_alerts ? <T key="t" c="r">Telegram off</T> : null],
    rows: (c) => (c ? [
      ['In one line', `On each closed ${c.tf} ${c.symbol} candle, flag a ${c.trigger === 'sweep' ? 'wick through a key level that closes back (sweep · reclaim)' : 'candle pattern at a pivot level (touch)'} and alert it. It never places an order.`],
      ['Levels', [c.levels_pd && 'previous day high / low / close', c.levels_sessions && 'Asia / London / New York session highs and lows',
        c.levels_vwap && 'daily VWAP ±1σ', c.levels_profile && '24 h volume profile POC / VAH / VAL', c.levels_pivots && `${c.pivot_type} pivots`].filter(Boolean).join(' · ')],
      ['Counts when', [`it came from ≥ ${c.approach_atr} × ATR away within ${c.approach_candles} candles`, `ATR(14) ≥ ${c.atr_floor} pts`,
        `first ${c.touches_per_session || 'any'} sweep${c.touches_per_session === 1 ? '' : 's'} of a level per session`,
        `session weight: Asia ${c.session_asia} · London ${c.session_london} · New York ${c.session_ny}`]],
      ['Stop shown', c.stop_mode === 'wick' ? `sweep wick − ${c.stop_wick_pad} pts, at most ${c.stop_cap_atr} × ATR from the close (information only)` : `pattern low − ${c.stop_pad} pts, at most ${c.max_stop} pts (information only)`],
      ['Alerts', `${c.sweep_alerts ? 'Telegram on' : 'Telegram off (stored and charted only)'} · ${win(c.alert_from, c.alert_until)} IST · one per level and direction per ${c.cooldown_candles} candles · grade ≥ ${c.min_alert_grade} · each scored ${c.score_after_min} min later`],
      ['Where to look', 'Strategies → ₿ BTC patterns → levels & sweeps (chart, detections table)'],
    ] : []),
  },
  {
    id: 'guide-tips', key: 'tips', chip: 'Tips follower (Kite)', title: '💡 Tips follower (Kite)', meta: 'channel calls · auto / click',
    code: 'backend/tips/plan.py · book.py · kite_orders.py · kite_auto.py', tab: 'Research → 💡 Tips (Settings)',
    tags: (c) => [<T key="p">PAPER</T>, c?.kite_mode === 'click' || c?.kite_mode === 'auto' ? <T key="r">REAL · {c.kite_mode}</T>
      : c?.kite_mode === 'dry' ? <T key="r" c="g">Kite dry run</T> : <T key="r" c="g">Kite off</T>, c?.enabled ? <T key="e" c="g">enabled</T> : <T key="e" c="r">reader off</T>],
    rows: (c) => (c ? [
      ['In one line', 'Read a Telegram channel\'s option calls, decode each into a plan (entry, stop, targets), follow it on a paper book and, when switched on, on Kite.'],
      ['Kite mode', `${c.kite_mode} (off · dry = simulated fills · click = each leg by your click · auto = armed by the app) · ${c.kite_product}`],
      ['Entry', [`levels: "above X" rests as a stop-entry, "at X" / a zone as a limit, an index level is watched by the app and bought on the cross`,
        `entries only ${win(c.kite_entry_from, c.kite_entry_until)} · a level passed by more than ${c.kite_chase_pct} % is not chased`,
        c.kite_level_check ? 'level fix: a premium level under ¼ or over 4× the live premium waits for the channel\'s correction' : 'level check off',
        c.kite_margin_reduce ? 'margin short (Kite: insufficient funds) on 2+ lots: the entry / add goes once more with the lots that fit (97 % of the margin available) · on'
          : 'margin short: a rejected entry / add stays rejected (reduce lots off)',
        `auto: ${c.kite_auto_max_open} Kite hint${c.kite_auto_max_open === 1 ? '' : 's'} open at once · never averaged`]],
      ['Size', `${c.kite_size_mode} mode · ${c.lots} lot default · ${c.kite_max_lots} lots max · loss at the stop ≤ ${inr(c.kite_risk_per_trade)} per trade`],
      ['Exits', [`stop: the channel's SL (only the stop rests on Kite)${c.kite_default_stop ? ` · none posted → a provisional ${c.kite_default_stop} % stop` : ''}`,
        'index SL ("SL SENSEX 84,400"): the app watches the index; a premium backstop rests on Kite ~15 % past the expected premium',
        `T1: ${c.partial_at_t1 ? 'half booked' : 'no partial'}${c.trail_to_cost_after_t1 ? ', stop to cost' : ''} · T2: ${c.kite_t2_part} · targets are watched by the app`,
        `the channel's exits ${c.auto_follow_channel_exit ? 'followed' : 'not followed'} · book part with one lot: ${c.kite_auto_book_part}`,
        `time stop ${ampm(c.intraday_time_stop)} (option buys)`]],
      ['No trade', `kill switch · ${c.kite_max_entries_day} entries a day · daily loss cap ${inr(c.kite_loss_cap)} · outside market hours / the entry window · no Kite login`],
      ['Where to look', 'Research → 💡 Tips (cards, Kite legs, track record) · Home tips · Telegram: every hint and follow-up'],
    ] : []),
  },
  {
    id: 'guide-legacy', key: 'legacy', chip: 'Legacy 1m · read-only', title: '₿ Legacy 1m scalper', meta: 'records kept',
    code: 'backend/crypto/scalper.py', tab: 'the legacy 1m tab (read-only)',
    tags: (x) => [x?.scalper_on ? <T key="s">PAPER · running</T> : <T key="s" c="r">stopped · read-only</T>],
    rows: (x) => [
      ['In one line', 'The old 1-minute trend-pullback scalper on BTCUSD perpetual: paper only, no key read, nothing sent to Delta.'],
      ['Status', `${x?.scalper_on ? 'switched on' : 'stopped'} · ${n(x?.signals)} signals recorded and kept (never deleted)`],
      ['Rules (when it ran)', `EMA 9 / 21, RSI 7, ATR 14, VWAP on closed 1m candles · ${n(x?.session_min)}-minute sessions · 1R from the swing / ATR, target ${n(x?.rr, 2)} R, stop to entry at +${n(x?.be_r, 2)} R${x?.trail ? ', a trailing runner lot' : ''}`],
      ['Where to look', 'Strategies → ₿ BTC patterns → legacy 1m (sessions, signals, CSV)'],
    ],
  },
];

const fromHash = () => {
  const p = window.location.hash.replace(/^#\/?/, '').split('/')[2] || '';
  return BLOCKS.some((b) => b.id === p) ? p : null;
};

function Block({ b, x, open, onToggle }) {
  const rows = b.rows(x);
  return <details id={b.id} className="sg-block" open={open} onToggle={(e) => onToggle(b.id, e.currentTarget.open)}>
    <summary><b>{b.title}</b>{b.tags(x)}<span className="sg-m">{b.meta}{x?.updated ? ` · updated ${x.updated}` : ''}</span></summary>
    <div className="sg-body">
      {rows.length ? rows.map(([k, v]) => <React.Fragment key={k}><span className="sg-k">{k}</span>
        {Array.isArray(v) ? <ol>{v.map((t) => <li key={t}>{t}</li>)}</ol> : <span>{v}</span>}</React.Fragment>)
        : <span className="sg-k sg-full">The live settings did not load: refresh the page.</span>}
      <div className="sg-foot">Code: {b.code} · every value is editable on {b.tab}</div>
    </div>
  </details>;
}

export default function StrategyGuide() {
  const [d, setD] = useState(null);
  const [err, setErr] = useState('');
  const [target, setTarget] = useState(fromHash);
  const [open, setOpen] = useState(() => new Set(fromHash() ? [fromHash()] : []));
  useEffect(() => { api.strategyGuide().then((x) => { setD(x); setErr(''); }).catch((e) => setErr(e.message)); }, []);
  useEffect(() => {
    const on = () => { const h = fromHash(); if (h) { setTarget(h); setOpen((o) => new Set([...o, h])); } };
    window.addEventListener('hashchange', on); window.addEventListener('popstate', on);
    return () => { window.removeEventListener('hashchange', on); window.removeEventListener('popstate', on); };
  }, []);
  useEffect(() => {                                       // scroll once the block exists (and again when the data fills it)
    if (!target) return undefined;
    const t = setTimeout(() => document.getElementById(target)?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 60);
    return () => clearTimeout(t);
  }, [target, d]);
  const toggle = useCallback((id, on) => setOpen((o) => {
    if (o.has(id) === on) return o;
    const s = new Set(o);
    if (on) s.add(id); else s.delete(id);
    return s;
  }), []);
  const jump = (id) => {
    setOpen((o) => new Set([...o, id]));
    setTarget(id);
    const want = `#/strategies/strategies/${id}`;
    if (window.location.hash !== want) window.history.replaceState(null, '', want);
    setTimeout(() => document.getElementById(id)?.scrollIntoView({ block: 'start', behavior: 'smooth' }), 30);
  };
  return <section className="sg" aria-label="How each strategy works">
    <h2 className="sg-h">📘 How each strategy works</h2>
    <div className="sg-sub">Written from the live settings, so the numbers here are always the ones running. One block per strategy; a new strategy cannot ship without its block.</div>
    {err && <div className="rbanner warn">The live settings did not load ({err}).</div>}
    <div className="sg-idx">{BLOCKS.map((b) => <button type="button" key={b.id} onClick={() => jump(b.id)}>{b.chip}</button>)}</div>
    {BLOCKS.map((b) => <Block key={b.id} b={b} x={d?.[b.key]} open={open.has(b.id)} onToggle={toggle} />)}
  </section>;
}
