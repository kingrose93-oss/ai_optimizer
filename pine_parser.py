#!/usr/bin/env python3
"""
Pine Script -> backtest.py + config.json 自动生成器
用法: python pine_parser.py [source.pine] [--dry-run]

功能:
  1. 解析 source.pine 中的所有 input.* 参数声明，提取默认值和范围
  2. 生成 config.json（参数取值范围中点，支持智能默认值）
  3. 识别 Pine 中的信号类型（趋势/震荡/均值回归）
  4. 生成完整的 backtest.py，支持做多和做空
"""

import re
import json
import sys
import os
from collections import OrderedDict

# ============================================================
#  第一部分: Pine Script 参数解析
# ============================================================

def parse_pine_inputs(filepath):
    """从 Pine Script 中提取所有 input 参数声明"""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    # 移除行注释和块注释，避免误匹配注释中的 input
    lines = content.split('\n')
    clean_lines = []
    in_block_comment = False
    for line in lines:
        if in_block_comment:
            if '*/' in line:
                line = line[line.index('*/') + 2:]
                in_block_comment = False
            else:
                clean_lines.append('')
                continue
        if '/*' in line:
            before = line[:line.index('/*')]
            after = line[line.index('/*') + 2:]
            if '*/' in after:
                line = before + after[after.index('*/') + 2:]
            else:
                line = before
                in_block_comment = True
        line = re.sub(r'//.*$', '', line)
        clean_lines.append(line)
    clean_content = '\n'.join(clean_lines)

    inputs = OrderedDict()

    # input.int(...)
    for m in re.finditer(
        r'(\w+)\s*=\s*input\.int\s*\(\s*([0-9.]+)\s*(?:,(.*))?\)',
        clean_content
    ):
        name = m.group(1)
        default = int(float(m.group(2)))
        opts = m.group(3) or ''
        info = {
            'type': 'int', 'default': default,
            'minval': None, 'maxval': None, 'step': None, 'title': None
        }
        info['title'] = _extract_str(opts, 'title')
        info['minval'] = _extract_num(opts, 'minval')
        info['maxval'] = _extract_num(opts, 'maxval')
        info['step'] = _extract_num(opts, 'step')
        inputs[name] = info

    # input.float(...)
    for m in re.finditer(
        r'(\w+)\s*=\s*input\.float\s*\(\s*([0-9.]+)\s*(?:,(.*))?\)',
        clean_content
    ):
        name = m.group(1)
        default = float(m.group(2))
        opts = m.group(3) or ''
        info = {
            'type': 'float', 'default': default,
            'minval': None, 'maxval': None, 'step': None, 'title': None
        }
        info['title'] = _extract_str(opts, 'title')
        info['minval'] = _extract_num(opts, 'minval')
        info['maxval'] = _extract_num(opts, 'maxval')
        info['step'] = _extract_num(opts, 'step')
        inputs[name] = info

    # input.bool(...)
    for m in re.finditer(
        r'(\w+)\s*=\s*input\.bool\s*\(\s*(true|false)\s*(?:,(.*))?\)',
        clean_content
    ):
        name = m.group(1)
        inputs[name] = {
            'type': 'bool',
            'default': m.group(2) == 'true',
            'title': _extract_str(m.group(3) or '', 'title')
        }

    # input.string(...)
    for m in re.finditer(
        r'(\w+)\s*=\s*input\.string\s*\(\s*"([^"]*)"\s*(?:,(.*))?\)',
        clean_content
    ):
        name = m.group(1)
        inputs[name] = {
            'type': 'string',
            'default': m.group(2),
            'title': _extract_str(m.group(3) or '', 'title'),
            'options': _extract_options(m.group(3) or '')
        }

    return inputs, clean_content


def _extract_str(opts, key):
    m = re.search(rf'{key}\s*=\s*"([^"]*)"', opts)
    return m.group(1) if m else None


def _extract_num(opts, key):
    # 支持 minval=X 和 minval: X 两种语法
    m = re.search(rf'{key}\s*[=:]\s*([0-9.]+)', opts)
    return float(m.group(1)) if m else None


def _extract_options(opts):
    m = re.search(r'options\s*:\s*\[([^\]]+)\]', opts)
    if not m:
        return None
    raw = m.group(1)
    return [s.strip().strip('"\'') for s in raw.split(',')]


# ============================================================
#  第二部分: 智能 config.json 生成
# ============================================================

# 对没有范围约束的参数，提供经验默认值
FALLBACK_DEFAULTS = {
    'emaFast': 20, 'emaMedium': 50, 'emaSlow': 100, 'emaCloud': 200,
    'atrPeriod': 14, 'rsiPeriod': 14,
    'macdFast': 12, 'macdSlow': 26, 'macdSignal': 9,
    'cloudLookback': 30, 'volumeLookback': 20,
    'atrMultiplier': 2.0, 'cloudExpansionThreshold': 1.5,
    'cloudContractionThreshold': 0.6, 'volumeThreshold': 1.5,
    'macdChangeThreshold': 1.2, 'riskRewardRatio': 2.0,
    'trailingStopMultiplier': 2.0, 'partialTakeProfit': 50.0,
    'leverage': 3.0, 'margin_per_trade_percent': 10.0,
    'fee_rate': 0.0002,
}


def generate_config(inputs):
    """根据解析到的 input 参数生成 config.json"""
    config = {}
    for name, info in inputs.items():
        # 跳过 bool 和 string 类型（UI 控件，非策略参数）
        if info['type'] in ('bool', 'string'):
            continue

        has_range = (info.get('minval') is not None and
                     info.get('maxval') is not None)

        if has_range:
            # 有范围：取中点，按 step 对齐
            lo, hi = info['minval'], info['maxval']
            mid = (lo + hi) / 2
            step = info.get('step')
            if step and step > 0:
                steps_from_lo = round((mid - lo) / step)
                mid = lo + steps_from_lo * step
            config[name] = round(mid, 4)
        else:
            # 无范围：使用 Pine 默认值，若无则取经验值
            config[name] = info['default']

    # 确保回测必需参数存在（这些是回测引擎需要但 Pine 可能未声明的）
    for key, val in FALLBACK_DEFAULTS.items():
        if key not in config:
            config[key] = val

    return config


# ============================================================
#  第三部分: Pine 信号模式识别
# ============================================================

def detect_signals(clean_content, inputs):
    """分析 Pine Script 中的信号逻辑模式"""
    result = {
        'indicators': set(),
        'signal_types': [],
        'has_cloud_system': False,
        'has_mean_reversion': False,
        'signal_patterns': {},
    }

    # 检测使用了哪些指标
    indicator_map = {
        'ema': r'\bta\.ema\b|\bema\w*\s*=\s*ta\.ema',
        'rsi': r'\bta\.rsi\b|\brsi\w*\s*=\s*ta\.rsi',
        'macd': r'\bta\.macd\b|\bmacd\b',
        'atr': r'\bta\.atr\b|\batr\w*\s*=\s*ta\.atr',
        'volume': r'\bvolume\b|\bvol\w*\s*=\s*ta\.sma\s*\(\s*volume',
        'sma': r'\bta\.sma\b',
    }
    for ind, pattern in indicator_map.items():
        if re.search(pattern, clean_content):
            result['indicators'].add(ind)

    # 检测云层系统
    if re.search(r'cloudState|cloudThickness|avgCloud', clean_content):
        result['has_cloud_system'] = True
        result['indicators'].add('cloud_system')

    # 检测信号类型
    signal_map = {
        'trend_long':    r'trend\w*[Ll]ong\w*[Cc]ond|trendLong\w*',
        'trend_short':   r'trend\w*[Ss]hort\w*[Cc]ond|trendShort\w*',
        'osc_long':      r'osc\w*[Ll]ong\w*[Cc]ond|oscLong\w*',
        'osc_short':     r'osc\w*[Ss]hort\w*[Cc]ond|oscShort\w*',
        'mean_rev_long': r'mean[Rr]ev\w*[Ll]ong|meanReversionLong',
        'mean_rev_short':r'mean[Rr]ev\w*[Ss]hort|meanReversionShort',
    }
    for sig_type, pattern in signal_map.items():
        match = re.search(pattern, clean_content)
        if match:
            result['signal_types'].append(sig_type)
            result['signal_patterns'][sig_type] = match.group(0)
            if 'mean_rev' in sig_type:
                result['has_mean_reversion'] = True

    # 按出现顺序排序
    result['signal_types'] = sorted(
        set(result['signal_types']),
        key=lambda s: clean_content.find(result['signal_patterns'].get(s, ''))
    )

    # 检测出场模式
    if re.search(r'trailingStop|trailing.*stop', clean_content, re.IGNORECASE):
        result['signal_patterns']['trailing_stop'] = 'trailing_stop'
    if re.search(r'partialTakeProfit|partial.*profit', clean_content, re.IGNORECASE):
        result['signal_patterns']['partial_tp'] = 'partial_tp'

    return result


# ============================================================
#  第四部分: backtest.py 代码生成
# ============================================================

def generate_backtest(signals):
    """生成完整的 backtest.py 源代码 (QuantDinger 回测指标逻辑)"""

    has_short = any(s.startswith(('trend_short', 'osc_short', 'mean_rev_short'))
                    for s in signals['signal_types'])
    has_mean_rev = signals['has_mean_reversion']

    code = '''\
import pandas as pd
import pandas_ta as ta
import json
import numpy as np
import os
import sys
from datetime import datetime


def _calculate_max_drawdown(values):
    """计算最大回撤 (QuantDinger 逻辑: 返回负数)"""
    if not values:
        return 0
    peak = values[0]
    max_dd = 0
    for value in values:
        if value > peak:
            peak = value
        if peak <= 0:
            continue
        dd = (peak - value) / peak * 100
        if dd > max_dd:
            max_dd = dd
    return -max_dd


def _calculate_sharpe(values, timeframe='1H', risk_free_rate=0.02):
    """计算夏普比率 (QuantDinger 逻辑)"""
    if len(values) < 2:
        return 0
    valid_values = [v for v in values if v > 0]
    if len(valid_values) < 2:
        return 0
    annualization_factor = {
        '1m': 252 * 24 * 60, '5m': 252 * 24 * 12,
        '15m': 252 * 24 * 4, '30m': 252 * 24 * 2,
        '1H': 252 * 24, '4H': 252 * 6,
        '1D': 252, '1W': 52,
    }.get(timeframe, 252 * 24)
    try:
        returns = np.diff(valid_values) / np.array(valid_values[:-1])
        returns = returns[np.isfinite(returns)]
        if len(returns) == 0:
            return 0
        avg_return = np.mean(returns) * annualization_factor
        std_return = np.std(returns) * np.sqrt(annualization_factor)
        if std_return == 0 or not np.isfinite(std_return):
            return 0
        sharpe = (avg_return - risk_free_rate) / std_return
        return sharpe if np.isfinite(sharpe) else 0
    except Exception:
        return 0


def _calculate_metrics(equity_curve, trades, initial_capital, timeframe, start_time, end_time, total_commission):
    """计算回测指标 (QuantDinger 逻辑)"""
    if not equity_curve:
        return {}
    final_value = equity_curve[-1]['value']
    total_return = (final_value - initial_capital) / initial_capital * 100
    try:
        actual_start_str = equity_curve[0]['time']
        actual_end_str = equity_curve[-1]['time']
        for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
            try:
                actual_start = datetime.strptime(actual_start_str, fmt)
                actual_end = datetime.strptime(actual_end_str, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError("cannot parse")
        actual_days = (actual_end - actual_start).total_seconds() / 86400
    except (KeyError, ValueError, IndexError):
        actual_days = (end_time - start_time).total_seconds() / 86400
    years = actual_days / 365.0
    annual_return = total_return / years if years > 0 else 0
    values = [e['value'] for e in equity_curve]
    max_drawdown = _calculate_max_drawdown(values)
    sharpe = _calculate_sharpe(values, timeframe)
    total_profit = final_value - initial_capital
    closing_trades = [t for t in trades if t.get('profit', 0) != 0]
    win_trades = [t for t in closing_trades if t['profit'] > 0]
    loss_trades = [t for t in closing_trades if t['profit'] < 0]
    total_trades = len(closing_trades)
    win_rate = len(win_trades) / total_trades * 100 if total_trades > 0 else 0
    total_wins = sum(t['profit'] for t in win_trades)
    total_losses = abs(sum(t['profit'] for t in loss_trades))
    profit_factor = total_wins / total_losses if total_losses > 0 else (total_wins if total_wins > 0 else 0)
    liquidated_count = len([t for t in trades if t.get('type') == 'liquidation'])
    return {
        'totalReturn': round(total_return, 2),
        'annualReturn': round(annual_return, 2),
        'maxDrawdown': round(max_drawdown, 2),
        'sharpeRatio': round(sharpe, 2),
        'winRate': round(win_rate, 2),
        'profitFactor': round(profit_factor, 2),
        'totalTrades': total_trades,
        'totalProfit': round(total_profit, 2),
        'totalCommission': round(total_commission, 2),
        'liquidatedCount': liquidated_count,
    }


def run_backtest(iteration_idx=None, folder_name=None):
    with open('config.json', 'r') as f:
        p = json.load(f)

    try:
        df = pd.read_csv('data.csv')
        if not pd.api.types.is_datetime64_any_dtype(df['timestamp']):
            df['timestamp'] = pd.to_datetime(df['timestamp'])
    except FileNotFoundError:
        print("\\u274c \\u627e\\u4e0d\\u5230 data.csv")
        return

    # 推断 timeframe
    if len(df) >= 2:
        delta_seconds = (df['timestamp'].iloc[1] - df['timestamp'].iloc[0]).total_seconds()
        tf_map = {60: '1m', 300: '5m', 900: '15m', 1800: '30m', 3600: '1H', 14400: '4H', 86400: '1D', 604800: '1W'}
        timeframe = tf_map.get(min(tf_map, key=lambda k: abs(k - delta_seconds)), '1H')
    else:
        timeframe = '1H'

    # --- \\u6307\\u6807\\u8ba1\\u7b97 ---
    df['ema_fast']  = ta.ema(df['close'], length=int(p['emaFast']))
    df['ema_med']   = ta.ema(df['close'], length=int(p['emaMedium']))
    df['ema_slow']  = ta.ema(df['close'], length=int(p['emaSlow']))
    df['ema_cloud'] = ta.ema(df['close'], length=int(p['emaCloud']))

    df['atr'] = ta.atr(df['high'], df['low'], df['close'], length=int(p['atrPeriod']))
    df['rsi'] = ta.rsi(df['close'], length=int(p['rsiPeriod']))

    macd = ta.macd(df['close'],
                   fast=int(p['macdFast']),
                   slow=int(p['macdSlow']),
                   signal=int(p['macdSignal']))
    if macd is not None:
        hist_col = [c for c in macd.columns if c.startswith('MACDh')][0]
        df['hist'] = macd[hist_col]
    else:
        df['hist'] = 0.0

    df['vol_avg']  = ta.sma(df['volume'], length=int(p['volumeLookback']))
    df['vol_ratio'] = np.where(df['vol_avg'] > 0, df['volume'] / df['vol_avg'], 1)
'''

    # 云层系统指标
    if signals['has_cloud_system']:
        code += '''
    df['cloud_thickness'] = abs(df['ema_slow'] - df['ema_cloud'])
    df['avg_cloud'] = ta.sma(df['cloud_thickness'], length=int(p['cloudLookback']))
'''

    code += '''
    df = df.dropna().reset_index(drop=True)
    if len(df) == 0:
        print("\\u274c \\u6570\\u636e\\u4e0d\\u8db3, \\u65e0\\u6cd5\\u56de\\u6d4b")
        return

    # --- \\u8d44\\u91d1\\u53d8\\u91cf ---
    initial_capital = 10000.0
    capital = initial_capital
    position = "none"
    pos_size = 0.0
    entry_price = 0.0
    entry_time = None
    stop_loss = 0.0
    take_profit1 = 0.0
    take_profit2 = 0.0
    liq_price = 0.0
    partial_closed = False
    current_signal_type = ""
    fee_rate = p.get('fee_rate', 0.0002)

    equity_curve = []
    trades = []
    total_commission_paid = 0.0
    is_liquidated = False
    liquidated_count = 0

    start_time = df['timestamp'].iloc[0]
    end_time = df['timestamp'].iloc[-1]

    for i in range(1, len(df)):
        if is_liquidated:
            break

        c = df.iloc[i]
        prev = df.iloc[i-1]

        # \\u8d44\\u91d1\\u8017\\u5c3d (\\u672a\\u6301\\u4ed3) -> \\u7206\\u4ed3
        if position == "none" and capital <= 1.0:
            is_liquidated = True
            capital = 0
            trades.append({'time': str(c['timestamp']), 'type': 'liquidation', 'price': round(float(c['close']), 4), 'amount': 0, 'profit': -initial_capital, 'balance': 0})
            equity_curve.append({'time': str(c['timestamp']), 'value': 0})
            liquidated_count += 1
            break

        # \\u6743\\u76ca\\u66f2\\u7ebf (mark-to-market)
        if position == "long":
            mark_value = capital + (c['close'] - entry_price) * pos_size
        elif position == "short":
            mark_value = capital + (entry_price - c['close']) * pos_size
        else:
            mark_value = capital
        equity_curve.append({'time': str(c['timestamp']), 'value': round(max(mark_value, 0), 2)})

        # --- \\u4e91\\u5c42\\u72b6\\u6001 ---
        cloud_state = "neutral"
'''

    if signals['has_cloud_system']:
        code += '''\
        if c['avg_cloud'] > 0:
            ratio = c['cloud_thickness'] / c['avg_cloud']
            if ratio > p['cloudExpansionThreshold']:
                cloud_state = "expansion"
            elif ratio < p['cloudContractionThreshold']:
                cloud_state = "contraction"
'''

    # ===== 进场信号 =====
    code += '''
        # ========== \\u8fdb\\u573a\\u4fe1\\u53f7 ==========
        long_signal = False
        short_signal = False
        long_signal_type = ""
        short_signal_type = ""
'''

    # 趋势多
    if 'trend_long' in signals['signal_types']:
        code += '''
        # \\u8d8b\\u52bf\\u591a
        if (cloud_state in ["expansion", "neutral"] \\
            and c['close'] > c['ema_fast'] > c['ema_med'] > c['ema_slow'] \\
            and c['close'] > c['ema_med'] + p.get('atrMultiplier', 1.5) * c['atr'] \\
            and c['vol_ratio'] > p['volumeThreshold'] \\
            and c['hist'] > prev['hist'] * p['macdChangeThreshold']):
            long_signal = True
            long_signal_type = "trend"
'''

    # 趋势空
    if 'trend_short' in signals['signal_types']:
        code += '''
        # \\u8d8b\\u52bf\\u7a7a
        if (cloud_state in ["expansion", "neutral"] \\
            and c['close'] < c['ema_fast'] < c['ema_med'] < c['ema_slow'] \\
            and c['close'] < c['ema_med'] - p.get('atrMultiplier', 1.5) * c['atr'] \\
            and c['vol_ratio'] > p['volumeThreshold'] \\
            and c['hist'] < prev['hist'] / p['macdChangeThreshold']):
            short_signal = True
            short_signal_type = "trend"
'''

    # 震荡多
    if 'osc_long' in signals['signal_types']:
        code += '''
        # \\u9707\\u8361\\u591a
        if (cloud_state == "contraction"
            and c['rsi'] < 50
            and c['close'] <= c['ema_med'] - p['atrMultiplier'] * c['atr']
            and (c['ema_fast'] > prev['ema_fast'] and c['close'] > prev['close'])):
            long_signal = True
            long_signal_type = "osc"
'''

    # 震荡空
    if 'osc_short' in signals['signal_types']:
        code += '''
        # \\u9707\\u8361\\u7a7a
        if (cloud_state == "contraction"
            and c['rsi'] > 50
            and c['close'] >= c['ema_med'] + p['atrMultiplier'] * c['atr']
            and (c['ema_fast'] < prev['ema_fast'] and c['close'] < prev['close'])):
            short_signal = True
            short_signal_type = "osc"
'''

    # 均值回归多
    if 'mean_rev_long' in signals['signal_types']:
        code += '''
        # \\u5747\\u503c\\u56de\\u5f52\\u591a
        if (c['rsi'] < 30
            and c['close'] < c['ema_slow'] - 1.5 * c['atr']
            and c['close'] > prev['close']
            and c['volume'] > c['vol_avg'] * 1.2):
            long_signal = True
            long_signal_type = "meanRev"
'''

    # 均值回归空
    if 'mean_rev_short' in signals['signal_types']:
        code += '''
        # \\u5747\\u503c\\u56de\\u5f52\\u7a7a
        if (c['rsi'] > 70
            and c['close'] > c['ema_slow'] + 1.5 * c['atr']
            and c['close'] < prev['close']
            and c['volume'] > c['vol_avg'] * 1.2):
            short_signal = True
            short_signal_type = "meanRev"
'''

    # ===== 出场逻辑 (先平仓再开仓) =====
    code += '''
        # ========== \\u51fa\\u573a\\u7ed3\\u7b97 (\\u5148\\u5e73\\u4ed3\\u518d\\u5f00\\u4ed3) ==========
        if position == "long":
            # \\u8ffd\\u8e2a\\u6b62\\u635f: \\u4ec5\\u8d8b\\u52bf\\u548c\\u5747\\u503c\\u56de\\u5f52\\u4ea4\\u6613\\u542f\\u7528
            if current_signal_type in ("trend", "meanRev"):
                new_sl = min(entry_price - p.get('trailingStopMultiplier', 2.0) * c['atr'], c['ema_med'])
                if new_sl > stop_loss:
                    stop_loss = new_sl

            exit_px = 0; reason = ""
            if c['low'] <= liq_price:
                exit_px = liq_price; reason = "\\u7206\\u4ed3\\u5f3a\\u5e73"; is_liquidated = True; liquidated_count += 1
            elif c['low'] <= stop_loss:
                exit_px = stop_loss; reason = "\\u6b62\\u635f"
            elif c['high'] >= take_profit2:
                exit_px = take_profit2; reason = "\\u6b62\\u76c8"
            elif not partial_closed and c['high'] >= take_profit1:
                partial_closed = True
                # \\u90e8\\u5206\\u6b62\\u76c8: \\u5e73\\u6389 partialTakeProfit% \\u4ed3\\u4f4d
                partial_pct = p.get('partialTakeProfit', 50.0) / 100
                partial_size = pos_size * partial_pct
                gross = (take_profit1 - entry_price) * partial_size
                fees = partial_size * entry_price * fee_rate + partial_size * take_profit1 * fee_rate
                net = gross - fees
                capital += net
                total_commission_paid += fees
                pos_size -= partial_size
                trades.append({
                    'time': str(c['timestamp']), 'type': 'partial_close_long', 'price': round(take_profit1, 4),
                    'amount': round(partial_size, 4), 'profit': round(net, 2),
                    'balance': round(max(capital, 0), 2), 'reason': '\\u90e8\\u5206\\u6b62\\u76c8', 'commission': round(fees, 2),
                })
                if equity_curve:
                    equity_curve[-1] = {'time': str(c['timestamp']), 'value': round(max(capital, 0), 2)}
            elif c['rsi'] > 75 and c['close'] < prev['close']:
                exit_px = c['close']; reason = "RSI\\u4fe1\\u53f7\\u51fa\\u573a"

            if exit_px > 0:
                gross = (exit_px - entry_price) * pos_size
                fees = pos_size * entry_price * fee_rate + pos_size * exit_px * fee_rate
                net = gross - fees
                capital += net
                total_commission_paid += fees
                trade_type = 'liquidation' if is_liquidated else 'close_long'
                trades.append({
                    'time': str(c['timestamp']), 'type': trade_type, 'price': round(exit_px, 4),
                    'amount': round(pos_size, 4), 'profit': round(net, 2),
                    'balance': round(max(capital, 0), 2), 'reason': reason, 'commission': round(fees, 2),
                })
                if is_liquidated:
                    trades[-1]['balance'] = 0
                if equity_curve:
                    equity_curve[-1] = {'time': str(c['timestamp']), 'value': round(max(capital, 0), 2)}
                position = "none"; pos_size = 0.0; partial_closed = False
'''

    if has_short:
        code += '''
        elif position == "short":
            if current_signal_type in ("trend", "meanRev"):
                new_sl = max(entry_price + p.get('trailingStopMultiplier', 2.0) * c['atr'], c['ema_med'])
                if new_sl < stop_loss:
                    stop_loss = new_sl

            exit_px = 0; reason = ""
            if c['high'] >= liq_price:
                exit_px = liq_price; reason = "\\u7206\\u4ed3\\u5f3a\\u5e73"; is_liquidated = True; liquidated_count += 1
            elif c['high'] >= stop_loss:
                exit_px = stop_loss; reason = "\\u6b62\\u635f"
            elif c['low'] <= take_profit2:
                exit_px = take_profit2; reason = "\\u6b62\\u76c8"
            elif not partial_closed and c['low'] <= take_profit1:
                partial_closed = True
                partial_pct = p.get('partialTakeProfit', 50.0) / 100
                partial_size = pos_size * partial_pct
                gross = (entry_price - take_profit1) * partial_size
                fees = partial_size * entry_price * fee_rate + partial_size * take_profit1 * fee_rate
                net = gross - fees
                capital += net
                total_commission_paid += fees
                pos_size -= partial_size
                trades.append({
                    'time': str(c['timestamp']), 'type': 'partial_close_short', 'price': round(take_profit1, 4),
                    'amount': round(partial_size, 4), 'profit': round(net, 2),
                    'balance': round(max(capital, 0), 2), 'reason': '\\u90e8\\u5206\\u6b62\\u76c8', 'commission': round(fees, 2),
                })
                if equity_curve:
                    equity_curve[-1] = {'time': str(c['timestamp']), 'value': round(max(capital, 0), 2)}
            elif c['rsi'] < 25 and c['close'] > prev['close']:
                exit_px = c['close']; reason = "RSI\\u4fe1\\u53f7\\u51fa\\u573a"

            if exit_px > 0:
                gross = (entry_price - exit_px) * pos_size
                fees = pos_size * entry_price * fee_rate + pos_size * exit_px * fee_rate
                net = gross - fees
                capital += net
                total_commission_paid += fees
                trade_type = 'liquidation' if is_liquidated else 'close_short'
                trades.append({
                    'time': str(c['timestamp']), 'type': trade_type, 'price': round(exit_px, 4),
                    'amount': round(pos_size, 4), 'profit': round(net, 2),
                    'balance': round(max(capital, 0), 2), 'reason': reason, 'commission': round(fees, 2),
                })
                if is_liquidated:
                    trades[-1]['balance'] = 0
                if equity_curve:
                    equity_curve[-1] = {'time': str(c['timestamp']), 'value': round(max(capital, 0), 2)}
                position = "none"; pos_size = 0.0; partial_closed = False
'''

    # ===== 开仓逻辑 (Pine-aligned: ATR-based SL/TP) =====
    code += '''
        # ========== \\u5f00\\u4ed3 (Pine-aligned: ATR-based SL/TP) ==========
        if position == "none" and not is_liquidated:
            lev = p.get('leverage', 1.0)
            margin_pct = p.get('margin_per_trade_percent', 10.0) / 100
            rr = p.get('riskRewardRatio', 1.5)
            ts_mult = p.get('trailingStopMultiplier', 2.0)

            if long_signal:
                entry_price = c['close']
                entry_time = c['timestamp']
                current_signal_type = long_signal_type
                # Pine's dynamicStopLoss(close, true): min(entry - ts_mult * atr, ema34)
                sl_from_atr = entry_price - ts_mult * c['atr']
                stop_loss = min(sl_from_atr, c['ema_med'])
                risk_amount = entry_price - stop_loss
                if risk_amount <= 0:
                    risk_amount = c['atr'] * 0.5
                take_profit1 = entry_price + risk_amount * rr * 0.6
                take_profit2 = entry_price + risk_amount * rr
                liq_price = entry_price * (1 - (1 / lev) + 0.005)
                stop_loss = max(stop_loss, liq_price * 1.001)
                partial_closed = False

                margin = capital * margin_pct
                pos_size = (margin * lev) / entry_price
                if pos_size > 0: position = "long"
'''

    if has_short:
        code += '''
            elif short_signal:
                entry_price = c['close']
                entry_time = c['timestamp']
                current_signal_type = short_signal_type
                sl_from_atr = entry_price + ts_mult * c['atr']
                stop_loss = max(sl_from_atr, c['ema_med'])
                risk_amount = stop_loss - entry_price
                if risk_amount <= 0:
                    risk_amount = c['atr'] * 0.5
                take_profit1 = entry_price - risk_amount * rr * 0.6
                take_profit2 = entry_price - risk_amount * rr
                liq_price = entry_price * (1 + (1 / lev) - 0.005)
                stop_loss = min(stop_loss, liq_price * 0.999)
                partial_closed = False

                margin = capital * margin_pct
                pos_size = (margin * lev) / entry_price
                if pos_size > 0: position = "short"
'''

    # ===== 强制平仓 + 指标计算 + 报告 =====
    code += '''
    # --- \\u5f3a\\u5236\\u5e73\\u4ed3\\u672a\\u4e86\\u7ed3\\u6301\\u4ed3 ---
    if position != "none" and len(df) > 0:
        last_row = df.iloc[-1]
        last_price = float(last_row['close'])
        if position == "long":
            gross = (last_price - entry_price) * pos_size
        else:
            gross = (entry_price - last_price) * pos_size
        fees = pos_size * entry_price * fee_rate + pos_size * last_price * fee_rate
        net = gross - fees
        capital += net
        total_commission_paid += fees
        trades.append({
            'time': str(last_row['timestamp']), 'type': f'close_{position}',
            'price': round(last_price, 4), 'amount': round(pos_size, 4),
            'profit': round(net, 2), 'balance': round(max(capital, 0), 2),
            'reason': '\\u56de\\u6d4b\\u7ed3\\u675f\\u5f3a\\u5e73', 'commission': round(fees, 2),
        })
        if equity_curve:
            equity_curve[-1]['value'] = round(max(capital, 0), 2)

    # --- QuantDinger \\u98ce\\u683c\\u6307\\u6807\\u8ba1\\u7b97 ---
    metrics = _calculate_metrics(equity_curve, trades, initial_capital, timeframe, start_time, end_time, total_commission_paid)

    max_dd_abs = abs(metrics.get('maxDrawdown', 0))
    score = round(
        (metrics.get('totalReturn', 0) * max(metrics.get('sharpeRatio', 0), 0) * metrics.get('winRate', 0))
        / max(max_dd_abs, 1), 2
    )

    result = {
        'totalReturn': metrics['totalReturn'],
        'annualReturn': metrics['annualReturn'],
        'maxDrawdown': metrics['maxDrawdown'],
        'sharpeRatio': metrics['sharpeRatio'],
        'winRate': metrics['winRate'],
        'profitFactor': metrics['profitFactor'],
        'totalTrades': metrics['totalTrades'],
        'totalProfit': metrics['totalProfit'],
        'totalCommission': metrics['totalCommission'],
        'liquidatedCount': metrics['liquidatedCount'],
        'finalCapital': round(capital, 2),
        'score': score,
    }

    with open('result.json', 'w') as f:
        json.dump(result, f, indent=4)

    if folder_name and iteration_idx:
        os.makedirs(folder_name, exist_ok=True)
        csv_file = os.path.join(folder_name, f"iter_{iteration_idx}_trades.csv")
    else:
        csv_file = 'trades.csv'

    trade_cols = ['time', 'type', 'price', 'amount', 'profit', 'balance', 'reason', 'commission']
    if trades:
        trades_df = pd.DataFrame(trades)
        for col in trade_cols:
            if col not in trades_df.columns:
                trades_df[col] = ''
        trades_df[trade_cols].to_csv(csv_file, index=False, encoding='utf-8-sig')
    else:
        pd.DataFrame(columns=trade_cols).to_csv(csv_file, index=False, encoding='utf-8-sig')

    liq_msg = f" | \\u7206\\u4ed3: {liquidated_count}\\u6b21" if liquidated_count > 0 else ""
    print(
        f"\\u56de\\u6d4b\\u7ed3\\u675f | \\u4ea4\\u6613: {metrics['totalTrades']}\\u6b21 | "
        f"\\u80dc\\u7387: {metrics['winRate']}% | "
        f"\\u6536\\u76ca: {metrics['totalReturn']}% | "
        f"\\u5e74\\u5316: {metrics['annualReturn']}% | "
        f"\\u590f\\u666e: {metrics['sharpeRatio']} | "
        f"\\u76c8\\u4e8f\\u6bd4: {metrics['profitFactor']} | "
        f"\\u56de\\u64a4: {metrics['maxDrawdown']}%"
        + liq_msg
    )

if __name__ == "__main__":
    if len(sys.argv) == 3:
        run_backtest(iteration_idx=sys.argv[1], folder_name=sys.argv[2])
    else:
        run_backtest()
'''
    return code


# ============================================================
#  第五部分: 主流程
# ============================================================

def main():
    pine_path = 'source.pine'
    dry_run = False

    for arg in sys.argv[1:]:
        if arg == '--dry-run':
            dry_run = True
        elif not arg.startswith('-'):
            pine_path = arg

    if not os.path.exists(pine_path):
        print(f"❌ 找不到 {pine_path}")
        sys.exit(1)

    print("=" * 55)
    print("\U0001f43e 肥猫量化 - Pine Script 自动解析器")
    print("=" * 55)
    print(f"⭐ 源文件: {pine_path}\n")

    # 1. 解析参数
    inputs, clean_content = parse_pine_inputs(pine_path)

    if not inputs:
        print("⚠️ 未检测到任何 input 参数声明，请检查 Pine 文件格式")
        sys.exit(1)

    print(f"✅ 解析到 {len(inputs)} 个参数:")
    for name, info in inputs.items():
        t = info['type']
        if t in ('bool', 'string'):
            print(f"   {name:30s} [{t:5s}] = {info['default']}")
        else:
            range_str = ""
            if info.get('minval') is not None or info.get('maxval') is not None:
                lo = info.get('minval', '?')
                hi = info.get('maxval', '?')
                range_str = f"  range: [{lo}, {hi}]"
            print(f"   {name:30s} [{t:5s}] = {info['default']}{range_str}")

    # 2. 生成 config.json
    config = generate_config(inputs)
    print(f"\n\U0001f4cb 生成 config.json ({len(config)} 个策略参数)")

    # 3. 检测信号模式
    signals = detect_signals(clean_content, inputs)
    print(f"\U0001f50d 检测到的指标: {', '.join(sorted(signals['indicators']))}")
    print(f"\U0001f4ca 信号类型: {', '.join(signals['signal_types']) or '未识别到明确信号'}")

    # 4. 生成 backtest.py
    backtest_code = generate_backtest(signals)
    print(f"\U0001f9ea 生成 backtest.py ({len(backtest_code)} 字符)")

    # 5. 写入文件
    if dry_run:
        print("\n⚠️ --dry-run 模式，未写入任何文件")
        print("\n--- config.json ---")
        print(json.dumps(config, indent=4, ensure_ascii=False))
        return

    with open('config.json', 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=4, ensure_ascii=False)
    print(f"\n✅ config.json 已写入")

    with open('backtest.py', 'w', encoding='utf-8') as f:
        f.write(backtest_code)
    print(f"✅ backtest.py 已写入")

    print("\n" + "=" * 55)
    print("\U0001f389 完成！请按顺序执行：")
    print("   1. python data.py          # 下载数据")
    print("   2. python backtest.py      # 验证回测")
    print("   3. python ai_optimizer.py  # AI 调参")
    print("   4. python apply_params.py  # 注入到 Pine Script")
    print("=" * 55)


if __name__ == "__main__":
    main()
