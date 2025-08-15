#!/usr/bin/env python3
"""
Pretty Trade Guider — ALIGNED with Guardeer_trader_strategy_with_charges_and_volume.py
This version uses identical indexing/volume/ATR conventions to the backtester so signals
should match one-to-one (prev-bar touch -> enter next bar open; ATR/volume taken at entry index).
"""
import argparse
import time
import signal
import sys
import threading
import platform
import subprocess
import os
import shutil
from dataclasses import dataclass
from typing import List, Optional, Tuple
import pandas as pd
import numpy as np
import yfinance as yf
from datetime import datetime

# ------------------ Notification helper (minimal) ------------------
_try_winsound = False
try:
    import winsound
    _try_winsound = True
except Exception:
    _try_winsound = False

def _play_winsound_file(sound_file):
    try:
        winsound.PlaySound(sound_file, winsound.SND_FILENAME | winsound.SND_ASYNC)
        return True
    except Exception:
        return False

def _play_winsound_beep(freq=800, dur=300):
    try:
        winsound.Beep(int(freq), int(dur))
        return True
    except Exception:
        return False

def _play_cmd_player(sound_file=None):
    players = ['paplay', 'aplay', 'afplay', 'play']
    for p in players:
        if shutil.which(p):
            try:
                if sound_file and os.path.exists(sound_file):
                    subprocess.Popen([p, sound_file], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    subprocess.Popen([p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            except Exception:
                pass
    return False

def _termux_notify(msg):
    try:
        if shutil.which('termux-notification'):
            subprocess.Popen(['termux-notification', '--title', 'TG SIGNAL', '--content', msg])
            return True
    except Exception:
        pass
    return False

def play_alert_sound_and_notify(text_msg: str = "Trade signal", sound_file: str = None):
    try:
        sys_plat = platform.system().lower()
        if 'android' in sys_plat or shutil.which('termux-notification'):
            if _termux_notify(text_msg):
                if shutil.which('termux-tts-speak'):
                    try:
                        subprocess.Popen(['termux-tts-speak', text_msg])
                    except Exception:
                        pass
                return
        if sys_plat.startswith('win'):
            if _try_winsound and sound_file and os.path.exists(sound_file):
                if _play_winsound_file(sound_file):
                    return
            if _try_winsound:
                if _play_winsound_beep():
                    return
            if sound_file and os.path.exists(sound_file):
                try:
                    subprocess.Popen(["powershell", "-NoProfile", "-Command",
                                      f"(New-Object Media.SoundPlayer '{sound_file}').Play()"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return
                except Exception:
                    pass
            print('\a', end='', flush=True)
            return
        if _play_cmd_player(sound_file):
            return
        print('\a', end='', flush=True)
    except Exception:
        try:
            print('\a', end='', flush=True)
        except Exception:
            pass

# ------------------ styling niceties ------------------
try:
    from colorama import init as colorama_init, Fore, Style
    colorama_init(autoreset=True)
except Exception:
    Fore = type('F', (), {'GREEN': '\u001b[32m', 'RED': '\u001b[31m', 'YELLOW': '\u001b[33m', 'CYAN': '\u001b[36m', 'MAGENTA': '\u001b[35m', 'WHITE':'\u001b[37m'})
    Style = type('S', (), {'BRIGHT': '\u001b[1m', 'NORMAL': ''})

try:
    import pyfiglet
    have_pyfiglet = True
except Exception:
    have_pyfiglet = False

# ------------------------------- helpers -----------------------------------
def to_float_scalar(x):
    if isinstance(x, pd.Series):
        return float(x.iloc[0])
    try:
        arr = np.asarray(x)
        if arr.size == 1:
            return float(arr.item())
    except Exception:
        pass
    return float(x)

def try_yf_download(symbol: str, interval: str, period: str) -> Optional[pd.DataFrame]:
    try:
        df = yf.download(symbol, interval=interval, period=period, progress=False, auto_adjust=True)
        if df is None or df.empty:
            return None
        df = df[['Open', 'High', 'Low', 'Close', 'Volume']].dropna()
        df.index = pd.to_datetime(df.index)
        return df
    except Exception:
        return None

def get_data(symbol: str, interval: str='30m', period: str='1mo', csv_path: Optional[str]=None) -> pd.DataFrame:
    candidates = [
        symbol, symbol.upper(), symbol.replace('/', '-'),
        f"{symbol}-USD", f"{symbol}USD=X", f"{symbol}USD",
        f"{symbol}.NS", f"^{symbol.upper()}"
    ]
    seen = set()
    candidates = [s for s in candidates if not (s in seen or seen.add(s))]
    tried = []
    for s in candidates:
        tried.append(s)
        df = try_yf_download(s, interval, period)
        if df is not None:
            print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [data] downloaded {s} ({interval}, {period})")
            return df
    if csv_path:
        df = pd.read_csv(csv_path, parse_dates=True, index_col=0)
        required = {'Open','High','Low','Close','Volume'}
        if not required.issubset(set(df.columns)):
            raise ValueError("CSV must contain Open,High,Low,Close,Volume")
        df = df[['Open','High','Low','Close','Volume']].dropna()
        df.index = pd.to_datetime(df.index)
        print(f"[data] loaded CSV {csv_path}")
        return df
    raise ValueError(f"No data found. Tried: {tried}")

def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    high = df['High']; low = df['Low']; close = df['Close']
    tr1 = (high - low).abs()
    tr2 = (high - close.shift(1)).abs()
    tr3 = (low - close.shift(1)).abs()
    tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
    return tr.rolling(n, min_periods=1).mean()

def detect_pivots(df: pd.DataFrame, window: int = 5) -> Tuple[List[int], List[int]]:
    highs = df['High'].values; lows = df['Low'].values; n = len(df)
    piv_high, piv_low = [], []
    if n < (2 * window + 1):
        return piv_high, piv_low
    for i in range(window, n - window):
        center_h = highs[i]; center_l = lows[i]
        left_h = highs[i-window:i]; right_h = highs[i+1:i+1+window]
        left_l = lows[i-window:i];  right_l = lows[i+1:i+1+window]
        if center_h >= left_h.max() and center_h >= right_h.max():
            piv_high.append(i)
        if center_l <= left_l.min() and center_l <= right_l.min():
            piv_low.append(i)
    return piv_high, piv_low

@dataclass
class Zone:
    start_idx: int
    pivot_idx: int
    zone_low: float
    zone_high: float
    kind: str  # 'demand' or 'supply'

def build_zones(df: pd.DataFrame, atr_s: pd.Series, pivot_window: int = 5,
                zone_atr_width: float = 1.0, zone_atr_pad: float = 0.5) -> List[Zone]:
    def _col_as_series(df, col):
        s = df[col]
        if isinstance(s, pd.DataFrame):
            s = s.iloc[:,0]
        return s.astype(float)
    low_s = _col_as_series(df, 'Low')
    high_s = _col_as_series(df, 'High')

    ph, pl = detect_pivots(df, pivot_window)
    zones: List[Zone] = []
    for idx in pl:
        a = float(atr_s.iat[idx]) if idx < len(atr_s) else float(atr_s.iat[-1])
        p_low = float(low_s.iat[idx])
        zlow = p_low - a * zone_atr_pad
        zhigh = p_low + a * zone_atr_width
        start_idx = max(0, idx - pivot_window)
        zones.append(Zone(start_idx=start_idx, pivot_idx=idx, zone_low=float(zlow), zone_high=float(zhigh), kind='demand'))
    for idx in ph:
        a = float(atr_s.iat[idx]) if idx < len(atr_s) else float(atr_s.iat[-1])
        p_high = float(high_s.iat[idx])
        zhigh = p_high + a * zone_atr_pad
        zlow = p_high - a * zone_atr_width
        start_idx = max(0, idx - pivot_window)
        zones.append(Zone(start_idx=start_idx, pivot_idx=idx, zone_low=float(zlow), zone_high=float(zhigh), kind='supply'))
    zones.sort(key=lambda z: z.pivot_idx)
    return zones

# ------------------------------- volume helper (ALIGNED) -------------------------------
def volume_ok(df: pd.DataFrame, idx: int, lookback: int = 20, multiplier: float = 1.5, min_abs: float = 0.0) -> bool:
    """
    Aligned to backtester: idx is the entry-bar index (i). The function checks the previous bar
    at prev_idx = idx - 1 compared to avg of up-to lookback bars ending at prev_idx.
    """
    if 'Volume' not in df.columns:
        return True
    if idx < 2:
        return True
    prev_idx = idx - 1
    start = max(0, prev_idx - lookback + 1)
    window = df['Volume'].iloc[start:prev_idx+1].dropna()
    if window.empty:
        return True
    try:
        avg_vol = float(window.mean())
        prev_vol = float(df['Volume'].iat[prev_idx])
    except Exception:
        return True
    if min_abs and prev_vol < float(min_abs):
        return False
    if prev_vol < avg_vol * float(multiplier):
        return False
    return True

# ------------------------------- signal logic (ALIGNED) --------------------------------
def detect_zone_touches_and_signal(df: pd.DataFrame,
                                   zones: List[Zone],
                                   atr_s: pd.Series,
                                   rr: float = 1.2,
                                   sl_atr_mult: float = 0.45,
                                   pivot_window: int = 5,
                                   already_signaled:set = None,
                                   require_volume: bool = False,
                                   vol_lookback: int = 20,
                                   vol_multiplier: float = 1.5,
                                   min_volume_abs: float = 0.0):
    """
    Aligns exactly with run_backtest loop:
      - prev_idx = last completed bar index (len(df)-2) is used to detect touches
      - last_idx = entry bar index (len(df)-1) is used for entry/open and for ATR & volume
      - time returned is df.index[last_idx] (same as backtest entry_time)
    """
    if already_signaled is None:
        already_signaled = set()
    signals = []
    if len(df) < 2:
        return signals

    prev_idx = len(df) - 2   # previous completed bar (where touch is checked)
    last_idx = len(df) - 1   # entry bar (next open) — matches backtest's i
    prev = df.iloc[prev_idx]
    last = df.iloc[last_idx]
    prev_low = to_float_scalar(prev['Low'])
    prev_high = to_float_scalar(prev['High'])
    next_open = to_float_scalar(last['Open'])

    # ATR used from entry bar (last_idx) to match backtester raw_sl = ... * atr_s.iat[i]
    try:
        atr_val = float(atr_s.iat[last_idx]) if last_idx < len(atr_s) else float(atr_s.iat[-1])
    except Exception:
        atr_val = float(atr_s.iat[-1])

    candidates = [z for z in zones if (z.start_idx <= prev_idx <= z.pivot_idx + pivot_window)]
    for z in candidates:
        key = (z.pivot_idx, z.kind)
        if key in already_signaled:
            continue
        if z.kind == 'demand':
            touched = prev_low <= z.zone_high
            if touched:
                if require_volume and not volume_ok(df, last_idx, lookback=vol_lookback, multiplier=vol_multiplier, min_abs=min_volume_abs):
                    print(Fore.YELLOW + f"[VOL-SKIP] {df.index[last_idx]} {z.kind.upper()} pivot {z.pivot_idx} - prev volume too low (lookback={vol_lookback}, mult={vol_multiplier}, min_abs={min_volume_abs})")
                    continue
                sl = z.zone_low - atr_val * sl_atr_mult
                sl_dist = abs(next_open - sl)
                sl_pct = sl_dist / max(1e-12, abs(next_open))
                tp = next_open + sl_dist * rr
                signals.append({
                    'time': df.index[last_idx], 'side':'long','entry':next_open,'sl':float(sl),'tp':float(tp),'rr':rr,
                    'pivot_idx':z.pivot_idx,'zone_low':z.zone_low,'zone_high':z.zone_high,
                    'sl_dist':float(sl_dist),'sl_pct':float(sl_pct)
                })
                already_signaled.add(key)
        else:
            touched = prev_high >= z.zone_low
            if touched:
                if require_volume and not volume_ok(df, last_idx, lookback=vol_lookback, multiplier=vol_multiplier, min_abs=min_volume_abs):
                    print(Fore.YELLOW + f"[VOL-SKIP] {df.index[last_idx]} {z.kind.upper()} pivot {z.pivot_idx} - prev volume too low (lookback={vol_lookback}, mult={vol_multiplier}, min_abs={min_volume_abs})")
                    continue
                sl = z.zone_high + atr_val * sl_atr_mult
                sl_dist = abs(sl - next_open)
                sl_pct = sl_dist / max(1e-12, abs(next_open))
                tp = next_open - sl_dist * rr
                signals.append({
                    'time': df.index[last_idx], 'side':'short','entry':next_open,'sl':float(sl),'tp':float(tp),'rr':rr,
                    'pivot_idx':z.pivot_idx,'zone_low':z.zone_low,'zone_high':z.zone_high,
                    'sl_dist':float(sl_dist),'sl_pct':float(sl_pct)
                })
                already_signaled.add(key)
    return signals

# ------------------------------- pretty print --------------------------------
def pretty_print_signal(s, symbol, risky_sl_pct=0.03, bigfont=False):
    t = s['time']
    tstr = pd.to_datetime(t).tz_convert('Asia/Kolkata').strftime('%Y-%m-%d %H:%M:%S%z') if hasattr(t, 'tz_convert') else str(t)

    side = s['side'].upper()
    entry = s['entry']
    sl = s['sl']
    tp = s['tp']
    rr = s['rr']
    pivot = s['pivot_idx']
    sl_dist = s.get('sl_dist', abs(entry - sl))
    sl_pct = s.get('sl_pct', sl_dist / max(1e-12, abs(entry)))
    disp_side = 'SHORT' if side == 'LONG' else 'LONG'
    if bigfont and have_pyfiglet:
        fig = pyfiglet.figlet_format(side, width=80)
        print(Fore.CYAN + Style.BRIGHT + fig)
    elif bigfont:
        print(Fore.CYAN + Style.BRIGHT + f"===== {disp_side} =====")

    side_label = f"SIDE: {disp_side}"
    if side == 'LONG':
        print(Style.BRIGHT + Fore.GREEN + side_label)
    else:
        print(Style.BRIGHT + Fore.YELLOW + side_label)

    header = f"[TG] {tstr} {symbol}"
    print(Style.BRIGHT + Fore.MAGENTA + header)

    entry_line = (f"ENTRY: {entry:.8f}  |  TG: {sl:.8f}  ({sl_dist:.2f} / {sl_pct*100:.2f}% of entry)  |  SL: {tp:.8f}(Dist = {entry - tp:.8f} ])  |  RR: {rr:.2f}  | pivot:{pivot}")
    if disp_side == 'LONG':
        print(Fore.GREEN + entry_line)
    else:
        print(Fore.YELLOW + entry_line)

    print(Fore.WHITE + f"zone_low={s['zone_low']:.8f} zone_high={s['zone_high']:.8f}")

    if sl_pct >= risky_sl_pct:
        warn = f"RISKY: SL is large ({sl_pct*100:.2f}% of entry)"
        print(Style.BRIGHT + Fore.RED + warn)
    elif sl_pct >= (risky_sl_pct / 2):
        warn = f"CAUTION: SL moderate ({sl_pct*100:.2f}% of entry)"
        print(Style.BRIGHT + Fore.YELLOW + warn)

    print(Style.BRIGHT + Fore.CYAN + ("-"*60))

# ------------------------------- runtime / main --------------------------------
RUNNING = True

def handle_sigint(signum, frame):
    global RUNNING
    print("\n[signal] Ctrl+C received — shutting down gracefully...")
    RUNNING = False

signal.signal(signal.SIGINT, handle_sigint)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--symbol', type=str, default='AVAX-USD', help='single symbol fallback')
    parser.add_argument('--symbols', type=str, default=None, help='comma-separated list of symbols to monitor (overrides --symbol)')
    parser.add_argument('--interval', type=str, default='30m')
    parser.add_argument('--period', type=str, default='10d')
    parser.add_argument('--poll', type=int, default=60)
    parser.add_argument('--pivot_window', type=int, default=5)
    parser.add_argument('--rr', type=float, default=1.2)
    parser.add_argument('--sl_atr_mult', type=float, default=0.45)
    parser.add_argument('--csv', type=str, default=None)
    parser.add_argument('--risky_sl_pct', type=float, default=0.03)
    parser.add_argument('--bigfont', action='store_true')
    parser.add_argument('--alert_wav', type=str, default='alert.wav')
    parser.add_argument('--require_volume', action='store_true')
    parser.add_argument('--vol_lookback', type=int, default=20)
    parser.add_argument('--vol_multiplier', type=float, default=1.5)
    parser.add_argument('--min_volume_abs', type=float, default=0.0)

    args = parser.parse_args()

    if args.symbols:
        symbols = [s.strip() for s in args.symbols.split(',') if s.strip()]
    else:
        symbols = [args.symbol]

    already_signaled_map = {sym: set() for sym in symbols}
    signal_log_file = 'signals_pretty.csv'
    try:
        if not os.path.exists(signal_log_file):
            with open(signal_log_file, 'w') as f:
                f.write('time,symbol,side,entry,tp,sl,rr,pivot_idx,zone_low,zone_high,sl_dist,sl_pct\n')
    except Exception:
        pass

    print(f"[start] Pretty Trade Guider (ALIGNED) for symbols={symbols} interval={args.interval} period={args.period}")
    print("Press Ctrl+C to stop.")
    print(f"Volume filter enabled: {args.require_volume}; lookback={args.vol_lookback}, mult={args.vol_multiplier}, min_abs={args.min_volume_abs}")

    while RUNNING:
        for sym in symbols:
            try:
                df = get_data(sym, interval=args.interval, period=args.period, csv_path=args.csv)
            except Exception as e:
                print(Fore.RED + f"[error] data fetch failed for {sym}: " + str(e))
                continue

            atr_s = atr(df, n=14)
            zones = build_zones(df, atr_s, pivot_window=args.pivot_window, zone_atr_width=1.0, zone_atr_pad=0.5)

            signals = detect_zone_touches_and_signal(
                df, zones, atr_s,
                rr=args.rr, sl_atr_mult=args.sl_atr_mult, pivot_window=args.pivot_window,
                already_signaled=already_signaled_map.get(sym),
                require_volume=args.require_volume,
                vol_lookback=args.vol_lookback,
                vol_multiplier=args.vol_multiplier,
                min_volume_abs=args.min_volume_abs
            )

            for s in signals:
                msg = f"{sym} {s['side'].upper()} ENTRY {s['entry']:.2f}"
                threading.Thread(target=play_alert_sound_and_notify, args=(msg, args.alert_wav), daemon=True).start()
                pretty_print_signal(s, sym, risky_sl_pct=args.risky_sl_pct, bigfont=args.bigfont)
                try:
                    t = s['time']
                    tstr = pd.to_datetime(t).tz_convert('Asia/Kolkata').strftime('%Y-%m-%d %H:%M:%S%z') if hasattr(t, 'tz_convert') else str(t)
                    with open(signal_log_file, 'a') as f:
                        f.write(f"{tstr},{sym},{s['side']},{s['entry']:.8f},{s['sl']:.8f},{s['tp']:.8f},{s['rr']:.2f},{s['pivot_idx']},{s['zone_low']:.8f},{s['zone_high']:.8f},{s['sl_dist']:.8f},{s['sl_pct']:.8f}\n")
                except Exception as e:
                    print(Fore.YELLOW + "[warn] could not write to signal CSV: " + str(e))

        sleep_seconds = args.poll
        for _ in range(sleep_seconds):
            if not RUNNING:
                break
            time.sleep(1)

    print("[stop] Exiting Pretty Trade Guider (ALIGNED).")

if __name__ == '__main__':
    main()
