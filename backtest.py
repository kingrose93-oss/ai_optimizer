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
    """
    计算夏普比率 (QuantDinger 逻辑)

    Args:
        values: 权益曲线数值列表
        timeframe: 时间周期
        risk_free_rate: 无风险收益率 (年化)
    """
    if len(values) < 2:
        return 0

    # 过滤掉 0 值 (爆仓后的数据), 避免除以 0
    valid_values = [v for v in values if v > 0]
    if len(valid_values) < 2:
        return 0

    # 根据 timeframe 确定年化因子
    annualization_factor = {
        '1m': 252 * 24 * 60,
        '5m': 252 * 24 * 12,
        '15m': 252 * 24 * 4,
        '30m': 252 * 24 * 2,
        '1H': 252 * 24,
        '4H': 252 * 6,
        '1D': 252,
        '1W': 52,
    }.get(timeframe, 252 * 24)  # 默认按 1H

    try:
        # 计算逐期收益率
        returns = np.diff(valid_values) / np.array(valid_values[:-1])

        # 过滤无效值
        returns = returns[np.isfinite(returns)]
        if len(returns) == 0:
            return 0

        # 年化均值收益
        avg_return = np.mean(returns) * annualization_factor

        # 年化波动率
        std_return = np.std(returns) * np.sqrt(annualization_factor)

        if std_return == 0 or not np.isfinite(std_return):
            return 0

        # 夏普比率 = (年化收益 - 无风险利率) / 年化波动率
        sharpe = (avg_return - risk_free_rate) / std_return
        return sharpe if np.isfinite(sharpe) else 0
    except Exception:
        return 0


def _calculate_metrics(equity_curve, trades, initial_capital, timeframe, start_time, end_time, total_commission):
    """
    计算回测指标 (QuantDinger 逻辑)

    Args:
        equity_curve: [{'time': str, 'value': float}, ...]
        trades: [{'profit': float, ...}, ...]
        initial_capital: 初始资金
        timeframe: K线周期
        start_time: 回测起始时间 (datetime)
        end_time: 回测结束时间 (datetime)
        total_commission: 累计手续费
    """
    if not equity_curve:
        return {}

    final_value = equity_curve[-1]['value']
    total_return = (final_value - initial_capital) / initial_capital * 100

    # 年化收益率: 使用实际数据时间范围, 简单年化 (非复利)
    try:
        actual_start_str = equity_curve[0]['time']
        actual_end_str = equity_curve[-1]['time']
        # 支持多种时间格式
        for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
            try:
                actual_start = datetime.strptime(actual_start_str, fmt)
                actual_end = datetime.strptime(actual_end_str, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError("无法解析时间格式")
        actual_days = (actual_end - actual_start).total_seconds() / 86400
    except (KeyError, ValueError, IndexError):
        actual_days = (end_time - start_time).total_seconds() / 86400

    years = actual_days / 365.0
    annual_return = total_return / years if years > 0 else 0

    # 最大回撤
    values = [e['value'] for e in equity_curve]
    max_drawdown = _calculate_max_drawdown(values)

    # 夏普比率
    sharpe = _calculate_sharpe(values, timeframe)

    # 总盈亏
    total_profit = final_value - initial_capital

    # 胜率: 所有有盈亏的平仓交易
    closing_trades = [t for t in trades if t.get('profit', 0) != 0]
    win_trades = [t for t in closing_trades if t['profit'] > 0]
    loss_trades = [t for t in closing_trades if t['profit'] < 0]
    total_trades = len(closing_trades)
    win_rate = len(win_trades) / total_trades * 100 if total_trades > 0 else 0

    # 盈亏比: 总盈利 / 总亏损
    total_wins = sum(t['profit'] for t in win_trades)
    total_losses = abs(sum(t['profit'] for t in loss_trades))
    profit_factor = total_wins / total_losses if total_losses > 0 else (total_wins if total_wins > 0 else 0)

    # 爆仓次数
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


def _close_position(capital, entry_price, exit_price, position_size, fee_rate,
                    current_time, reason, position_type, trades, equity_curve,
                    total_commission_paid, is_liquidated=False, partial_pct=1.0):
    """
    统一平仓函数 (支持全平和部分平仓)

    Args:
        partial_pct: 平仓比例 (1.0=全平, 0.5=半仓)
    Returns:
        (new_capital, new_position_size, new_total_commission)
    """
    close_size = position_size * partial_pct
    if position_type == 'long':
        gross_profit = (exit_price - entry_price) * close_size
    else:
        gross_profit = (entry_price - exit_price) * close_size

    open_fee = close_size * entry_price * fee_rate
    close_fee = close_size * exit_price * fee_rate
    total_fee = open_fee + close_fee
    net_profit = gross_profit - total_fee
    capital += net_profit
    total_commission_paid += total_fee

    remaining_size = position_size - close_size
    trade_type = 'liquidation' if is_liquidated else f'close_{position_type}'
    if partial_pct < 1.0:
        trade_type = f'partial_close_{position_type}'

    trades.append({
        'time': str(current_time),
        'type': trade_type,
        'price': round(exit_price, 4),
        'amount': round(close_size, 4),
        'profit': round(net_profit, 2),
        'balance': round(max(capital, 0), 2),
        'reason': reason,
        'commission': round(total_fee, 2),
    })

    if is_liquidated:
        trades[-1]['balance'] = 0
        trades[-1]['type'] = 'liquidation'

    # 更新权益曲线
    if equity_curve:
        equity_curve[-1]['value'] = round(max(capital, 0), 2)

    return capital, remaining_size, total_commission_paid


def run_backtest(iteration_idx=None, folder_name=None):
    with open('config.json', 'r') as f:
        p = json.load(f)

    try:
        df = pd.read_csv('data.csv')
        if not pd.api.types.is_datetime64_any_dtype(df['timestamp']):
            df['timestamp'] = pd.to_datetime(df['timestamp'])
    except FileNotFoundError:
        print("❌ 找不到 data.csv")
        return

    # 推断 timeframe: 从数据间隔自动检测
    if len(df) >= 2:
        delta_seconds = (df['timestamp'].iloc[1] - df['timestamp'].iloc[0]).total_seconds()
        tf_map = {
            60: '1m', 300: '5m', 900: '15m', 1800: '30m',
            3600: '1H', 14400: '4H', 86400: '1D', 604800: '1W',
        }
        # 取最接近的
        timeframe = tf_map.get(min(tf_map, key=lambda k: abs(k - delta_seconds)), '1H')
    else:
        timeframe = '1H'

    # --- 计算指标 ---
    df['ema8'] = ta.ema(df['close'], length=p['emaFast'])
    df['ema34'] = ta.ema(df['close'], length=p['emaMedium'])
    df['ema89'] = ta.ema(df['close'], length=p['emaSlow'])
    df['ema144'] = ta.ema(df['close'], length=p['emaCloud'])
    df['cloudThickness'] = abs(df['ema89'] - df['ema144'])
    df['avgCloudThickness'] = ta.sma(df['cloudThickness'], length=p['cloudLookback'])
    df['rsi'] = ta.rsi(df['close'], length=p['rsiPeriod'])
    macd = ta.macd(df['close'], fast=p['macdFast'], slow=p['macdSlow'], signal=p['macdSignal'])
    if macd is not None:
        macd_hist_col = [c for c in macd.columns if c.startswith('MACDh')][0]
        df['histLine'] = macd[macd_hist_col]
    else:
        df['histLine'] = 0.0

    df['volAvg'] = ta.sma(df['volume'], length=p['volumeLookback'])
    df['volRatio'] = np.where(df['volAvg'] > 0, df['volume'] / df['volAvg'], 1)
    df['atr'] = ta.atr(df['high'], df['low'], df['close'], length=p.get('atrPeriod', 14))
    df = df.dropna().reset_index(drop=True)

    if len(df) == 0:
        print("❌ 数据不足, 无法回测")
        return

    # --- Pine Script 对齐的参数 ---
    risk_reward_ratio = p.get('riskRewardRatio', 1.5)
    trailing_stop_multiplier = p.get('trailingStopMultiplier', 2.0)
    partial_take_profit_pct = p.get('partialTakeProfit', 50.0) / 100  # 部分止盈比例
    leverage = p.get('leverage', 1.0)
    margin_percent = p.get('margin_per_trade_percent', 10.0) / 100
    fee_rate = p.get('fee_rate', 0.0002)

    # --- 资金与合约变量 ---
    initial_capital = 10000.0
    capital = initial_capital
    position = "none"       # "none" / "long" / "short"
    position_size = 0.0
    entry_price = 0.0
    entry_time = None

    # Pine 对齐的出场状态变量
    stop_loss = 0.0
    take_profit1 = 0.0     # 部分止盈目标
    take_profit2 = 0.0     # 全部止盈目标
    partial_closed = False  # 是否已部分平仓
    liq_price = 0.0
    current_signal_type = ""  # "trend" / "osc" / "meanRev"

    # === QuantDinger 风格数据结构 ===
    equity_curve = []
    trades = []
    total_commission_paid = 0.0

    is_liquidated = False
    liquidated_count = 0

    # 回测起止时间
    start_time = df['timestamp'].iloc[0]
    end_time = df['timestamp'].iloc[-1]

    for i in range(1, len(df)):
        current = df.iloc[i]
        prev = df.iloc[i-1]

        # 爆仓后直接停止
        if is_liquidated:
            break

        # 如果资金耗尽 (但未持仓), 标记爆仓
        if position == "none" and capital <= 1.0:
            is_liquidated = True
            liquidation_loss = -capital
            capital = 0
            trades.append({
                'time': str(current['timestamp']),
                'type': 'liquidation',
                'price': round(float(current['close']), 4),
                'amount': 0,
                'profit': liquidation_loss,
                'balance': 0,
            })
            equity_curve.append({'time': str(current['timestamp']), 'value': 0})
            liquidated_count += 1
            break

        # === 记录权益曲线 (每根K线 mark-to-market) ===
        if position == "long":
            mark_value = capital + (current['close'] - entry_price) * position_size
        elif position == "short":
            mark_value = capital + (entry_price - current['close']) * position_size
        else:
            mark_value = capital

        equity_curve.append({
            'time': str(current['timestamp']),
            'value': round(max(mark_value, 0), 2),
        })

        # === 信号计算 ===
        cloudState = "neutral"
        if current['cloudThickness'] > current['avgCloudThickness'] * p['cloudExpansionThreshold']:
            cloudState = "expansion"
        elif current['cloudThickness'] < current['avgCloudThickness'] * p['cloudContractionThreshold']:
            cloudState = "contraction"

        atr_val = current['atr']

        trendLongCond = (cloudState in ["expansion", "neutral"]) and \
                        (current['close'] > current['ema8'] > current['ema34'] > current['ema89']) and \
                        (current['close'] > current['ema34'] + p.get('atrMultiplier', 1.5) * atr_val) and \
                        (current['volRatio'] > p['volumeThreshold']) and \
                        (current['histLine'] > prev['histLine'] * p['macdChangeThreshold'])

        trendShortCond = (cloudState in ["expansion", "neutral"]) and \
                         (current['close'] < current['ema8'] < current['ema34'] < current['ema89']) and \
                         (current['close'] < current['ema34'] - p.get('atrMultiplier', 1.5) * atr_val) and \
                         (current['volRatio'] > p['volumeThreshold']) and \
                         (current['histLine'] < prev['histLine'] / p['macdChangeThreshold'])

        oscLongCond = (cloudState == "contraction") and \
                      (current['rsi'] < 50) and \
                      (current['close'] <= current['ema34'] - p.get('atrMultiplier', 1.5) * atr_val) and \
                      (current['ema8'] > prev['ema8'] and current['close'] > prev['close'])

        oscShortCond = (cloudState == "contraction") and \
                       (current['rsi'] > 50) and \
                       (current['close'] >= current['ema34'] + p.get('atrMultiplier', 1.5) * atr_val) and \
                       (current['ema8'] < prev['ema8'] and current['close'] < prev['close'])

        meanRevLong = (current['rsi'] < 30) and \
                      (current['close'] < current['ema89'] - 1.5 * atr_val) and \
                      (current['close'] > prev['close']) and \
                      (current['volume'] > current['volAvg'] * 1.2)

        meanRevShort = (current['rsi'] > 70) and \
                       (current['close'] > current['ema89'] + 1.5 * atr_val) and \
                       (current['close'] < prev['close']) and \
                       (current['volume'] > current['volAvg'] * 1.2)

        long_signal = trendLongCond or oscLongCond or meanRevLong
        short_signal = trendShortCond or oscShortCond or meanRevShort

        # 记录信号类型 (用于出场逻辑区分)
        long_signal_type = "trend" if trendLongCond else ("osc" if oscLongCond else "meanRev")
        short_signal_type = "trend" if trendShortCond else ("osc" if oscShortCond else "meanRev")

        # ================================================================
        #  出场逻辑 (先平仓再开仓)
        #  完全对齐 Pine Script 的 ATR 动态止损 + RR 止盈 + 部分平仓
        # ================================================================
        if position == "long":
            # 1. 追踪止损: 仅趋势和均值回归交易启用 (与 Pine 的 enableAdvancedExit 一致)
            #    震荡交易使用固定止损, 不做追踪
            if current_signal_type in ("trend", "meanRev"):
                new_sl = min(entry_price - trailing_stop_multiplier * atr_val, current['ema34'])
                if new_sl > stop_loss:
                    stop_loss = new_sl

            # 2. 检查出场条件 (按优先级: 爆仓 > 止损 > RSI信号出场 > 部分止盈 > 全部止盈)
            exit_price = 0
            exit_reason = ""

            if current['low'] <= liq_price:
                exit_price = liq_price
                exit_reason = "爆仓强平"
                is_liquidated = True
                liquidated_count += 1
                capital, position_size, total_commission_paid = _close_position(
                    capital, entry_price, exit_price, position_size, fee_rate,
                    current['timestamp'], exit_reason, 'long', trades, equity_curve,
                    total_commission_paid, is_liquidated=True)
                position = "none"

            elif current['low'] <= stop_loss:
                exit_price = stop_loss
                exit_reason = "追踪止损"
                capital, position_size, total_commission_paid = _close_position(
                    capital, entry_price, exit_price, position_size, fee_rate,
                    current['timestamp'], exit_reason, 'long', trades, equity_curve,
                    total_commission_paid)
                position = "none"

            elif current['rsi'] > 75 and current['close'] < prev['close']:
                # RSI 超买 + 价格开始回落 → 信号出场 (Pine 的 enableAdvancedExit)
                exit_price = current['close']
                exit_reason = "RSI超买出场"
                capital, position_size, total_commission_paid = _close_position(
                    capital, entry_price, exit_price, position_size, fee_rate,
                    current['timestamp'], exit_reason, 'long', trades, equity_curve,
                    total_commission_paid)
                position = "none"

            else:
                # 3. 部分止盈: 价格达到 TP1 且尚未部分平仓
                if not partial_closed and current['high'] >= take_profit1:
                    capital, position_size, total_commission_paid = _close_position(
                        capital, entry_price, take_profit1, position_size, fee_rate,
                        current['timestamp'], f"部分止盈({int(partial_take_profit_pct*100)}%)",
                        'long', trades, equity_curve, total_commission_paid,
                        partial_pct=partial_take_profit_pct)
                    partial_closed = True

                # 4. 全部止盈: 价格达到 TP2
                if current['high'] >= take_profit2:
                    exit_price = take_profit2
                    exit_reason = "全部止盈"
                    capital, position_size, total_commission_paid = _close_position(
                        capital, entry_price, exit_price, position_size, fee_rate,
                        current['timestamp'], exit_reason, 'long', trades, equity_curve,
                        total_commission_paid)
                    position = "none"

        elif position == "short":
            # 1. 追踪止损: 仅趋势和均值回归交易启用
            if current_signal_type in ("trend", "meanRev"):
                new_sl = max(entry_price + trailing_stop_multiplier * atr_val, current['ema34'])
                if new_sl < stop_loss:
                    stop_loss = new_sl

            # 2. 检查出场条件
            exit_price = 0
            exit_reason = ""

            if current['high'] >= liq_price:
                exit_price = liq_price
                exit_reason = "爆仓强平"
                is_liquidated = True
                liquidated_count += 1
                capital, position_size, total_commission_paid = _close_position(
                    capital, entry_price, exit_price, position_size, fee_rate,
                    current['timestamp'], exit_reason, 'short', trades, equity_curve,
                    total_commission_paid, is_liquidated=True)
                position = "none"

            elif current['high'] >= stop_loss:
                exit_price = stop_loss
                exit_reason = "追踪止损"
                capital, position_size, total_commission_paid = _close_position(
                    capital, entry_price, exit_price, position_size, fee_rate,
                    current['timestamp'], exit_reason, 'short', trades, equity_curve,
                    total_commission_paid)
                position = "none"

            elif current['rsi'] < 25 and current['close'] > prev['close']:
                # RSI 超卖 + 价格开始反弹 → 信号出场
                exit_price = current['close']
                exit_reason = "RSI超卖出场"
                capital, position_size, total_commission_paid = _close_position(
                    capital, entry_price, exit_price, position_size, fee_rate,
                    current['timestamp'], exit_reason, 'short', trades, equity_curve,
                    total_commission_paid)
                position = "none"

            else:
                # 3. 部分止盈
                if not partial_closed and current['low'] <= take_profit1:
                    capital, position_size, total_commission_paid = _close_position(
                        capital, entry_price, take_profit1, position_size, fee_rate,
                        current['timestamp'], f"部分止盈({int(partial_take_profit_pct*100)}%)",
                        'short', trades, equity_curve, total_commission_paid,
                        partial_pct=partial_take_profit_pct)
                    partial_closed = True

                # 4. 全部止盈
                if current['low'] <= take_profit2:
                    exit_price = take_profit2
                    exit_reason = "全部止盈"
                    capital, position_size, total_commission_paid = _close_position(
                        capital, entry_price, exit_price, position_size, fee_rate,
                        current['timestamp'], exit_reason, 'short', trades, equity_curve,
                        total_commission_paid)
                    position = "none"

        # ================================================================
        #  进场逻辑 (与 Pine Script 完全对齐)
        #  dynamicStopLoss(isLong) = min/max(entryPrice -/+ trailingStopMultiplier * atr, ema34)
        #  TP1 = entry +/- (entry - SL) * riskRewardRatio * 0.6
        #  TP2 = entry +/- (entry - SL) * riskRewardRatio
        # ================================================================
        if position == "none" and not is_liquidated:
            if long_signal:
                entry_price = current['close']
                entry_time = current['timestamp']
                current_signal_type = long_signal_type

                # Pine 的 dynamicStopLoss(close, true):
                #   math.min(entryPrice - trailingStopMultiplier * atr, ema34)
                sl_from_atr = entry_price - trailing_stop_multiplier * atr_val
                stop_loss = min(sl_from_atr, current['ema34'])

                # 杠杆仓位计算
                liq_price = entry_price * (1 - (1 / leverage) + 0.005)
                stop_loss = max(stop_loss, liq_price * 1.001)  # SL 不能低于爆仓价

                # Pine 的 TP1 / TP2 (防止 risk_amount 为负)
                risk_amount = entry_price - stop_loss
                if risk_amount <= 0:
                    risk_amount = atr_val * 0.5  # 兜底: 用半倍 ATR
                take_profit1 = entry_price + risk_amount * risk_reward_ratio * 0.6
                take_profit2 = entry_price + risk_amount * risk_reward_ratio
                partial_closed = False

                margin_used = capital * margin_percent
                trade_value = margin_used * leverage
                position_size = trade_value / entry_price

                if position_size > 0:
                    position = "long"

            elif short_signal:
                entry_price = current['close']
                entry_time = current['timestamp']
                current_signal_type = short_signal_type

                # Pine 的 dynamicStopLoss(close, false):
                #   math.max(entryPrice + trailingStopMultiplier * atr, ema34)
                sl_from_atr = entry_price + trailing_stop_multiplier * atr_val
                stop_loss = max(sl_from_atr, current['ema34'])

                liq_price = entry_price * (1 + (1 / leverage) - 0.005)
                stop_loss = min(stop_loss, liq_price * 0.999)  # SL 不能高于爆仓价

                # Pine 的 TP1 / TP2 (做空方向, 防止 risk_amount 为负)
                risk_amount = stop_loss - entry_price
                if risk_amount <= 0:
                    risk_amount = atr_val * 0.5
                take_profit1 = entry_price - risk_amount * risk_reward_ratio * 0.6
                take_profit2 = entry_price - risk_amount * risk_reward_ratio
                partial_closed = False

                margin_used = capital * margin_percent
                trade_value = margin_used * leverage
                position_size = trade_value / entry_price

                if position_size > 0:
                    position = "short"

    # === 强制平仓未了结持仓 (回测结束时) ===
    if position != "none" and len(df) > 0:
        last_row = df.iloc[-1]
        last_price = float(last_row['close'])
        capital, position_size, total_commission_paid = _close_position(
            capital, entry_price, last_price, position_size, fee_rate,
            last_row['timestamp'], '回测结束强平', position, trades, equity_curve,
            total_commission_paid)
        position = "none"

    # === 使用 QuantDinger 逻辑计算指标 ===
    metrics = _calculate_metrics(
        equity_curve=equity_curve,
        trades=trades,
        initial_capital=initial_capital,
        timeframe=timeframe,
        start_time=start_time,
        end_time=end_time,
        total_commission=total_commission_paid,
    )

    # 评分公式: 综合考虑收益、夏普、胜率, 惩罚回撤
    max_dd_abs = abs(metrics.get('maxDrawdown', 0))
    score = round(
        (metrics.get('totalReturn', 0) * max(metrics.get('sharpeRatio', 0), 0) * metrics.get('winRate', 0))
        / max(max_dd_abs, 1),
        2
    )

    # 输出结果 (camelCase, 与 QuantDinger 一致)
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

    # 保存交易记录
    if folder_name and iteration_idx:
        os.makedirs(folder_name, exist_ok=True)
        csv_filename = os.path.join(folder_name, f"iter_{iteration_idx}_trades.csv")
    else:
        csv_filename = 'trades.csv'

    trade_cols = ['time', 'type', 'price', 'amount', 'profit', 'balance', 'reason', 'commission']
    if trades:
        trades_df = pd.DataFrame(trades)
        for col in trade_cols:
            if col not in trades_df.columns:
                trades_df[col] = ''
        trades_df[trade_cols].to_csv(csv_filename, index=False, encoding='utf-8-sig')
    else:
        pd.DataFrame(columns=trade_cols).to_csv(csv_filename, index=False, encoding='utf-8-sig')

    liq_msg = f" | 💥爆仓: {liquidated_count}次" if liquidated_count > 0 else ""
    print(
        f"回测结束 | 交易: {metrics['totalTrades']}次 | "
        f"胜率: {metrics['winRate']}% | "
        f"收益: {metrics['totalReturn']}% | "
        f"年化: {metrics['annualReturn']}% | "
        f"夏普: {metrics['sharpeRatio']} | "
        f"盈亏比: {metrics['profitFactor']} | "
        f"回撤: {metrics['maxDrawdown']}%"
        + liq_msg
    )


if __name__ == "__main__":
    if len(sys.argv) == 3:
        run_backtest(iteration_idx=sys.argv[1], folder_name=sys.argv[2])
    else:
        run_backtest()
