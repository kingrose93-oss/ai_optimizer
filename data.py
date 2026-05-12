import ccxt
import pandas as pd
import time
import os

def download_data():
    print("="*40)
    print("🚀 肥猫量化 - CCXT 历史数据下载器")
    print("="*40)
    
    # 交互式输入
    symbol = input("1. 请输入交易对 (默认 BTC/USDT): ").strip().upper() or "BTC/USDT"
    timeframe = input("2. 请输入时间级别 (如 15m, 1h, 4h, 1d，默认 1h): ").strip() or "1h"
    days = input("3. 请输入下载天数 (默认 180): ").strip() or "180"
    days = int(days)

# 初始化币安交易所 (开启内置限流控制，防止被封 IP)
    # 代理配置: 如需代理，请设置环境变量 PROXY_URL (如 http://127.0.0.1:7897)
    proxy_url = os.environ.get('PROXY_URL', '')
    exchange_config = {'enableRateLimit': True}
    if proxy_url:
        exchange_config['proxies'] = {'http': proxy_url, 'https': proxy_url}
        print(f"   🌐 使用代理: {proxy_url}")
    exchange = ccxt.binance(exchange_config)
    
    # 计算起始时间戳
    since = exchange.milliseconds() - days * 24 * 60 * 60 * 1000
    all_ohlcv = []

    print(f"\n⏳ 正在连接 Binance，开始抓取 {symbol} ({timeframe}) 近 {days} 天的数据...")

    # 循环分页抓取 (突破单次 1000 条限制)
    while since < exchange.milliseconds():
        try:
            ohlcv = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=1000)
            if not ohlcv:
                break
            
            # 更新 since 为最后一条数据的时间戳 + 1毫秒，避免重复抓取
            since = ohlcv[-1][0] + 1  
            all_ohlcv.extend(ohlcv)
            print(f"   -> 已抓取 {len(all_ohlcv)} 条 K线数据...")
            
        except Exception as e:
            print(f"❌ 抓取中断: {e}")
            break

    # 数据处理与保存
    if all_ohlcv:
        df = pd.DataFrame(all_ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        
        # 去重（安全起见）
        df = df.drop_duplicates(subset=['timestamp']).reset_index(drop=True)
        df.to_csv('data.csv', index=False)
        print(f"\n✅ 下载完美结束！共获得 {len(df)} 根 K线。")
        print(f"📂 数据已保存至当前目录下的 data.csv")
    else:
        print("\n❌ 未抓取到任何数据，请检查网络或输入的交易对是否正确 (注意斜杠，如 ETH/USDT)。")

if __name__ == "__main__":
    download_data()