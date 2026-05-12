import json
import subprocess
import time
import re
import sys
import os
from datetime import datetime
from openai import OpenAI

# ==========================================
# 仅从环境变量读取，不再硬编码密钥
API_KEY = os.environ.get("MIMO_API_KEY")
BASE_URL = os.environ.get("MIMO_BASE_URL", "https://api.xiaomimimo.com/v1")
MODEL_NAME = os.environ.get("MIMO_MODEL", "mimo-v2.5-pro")
# ==========================================

if not API_KEY:
    print("❌ 未设置 MIMO_API_KEY 环境变量，请先 export MIMO_API_KEY=你的密钥")
    sys.exit(1)

client = OpenAI(api_key=API_KEY, base_url=BASE_URL)

def get_file_mtime(filepath):
    """获取文件修改时间戳，文件不存在返回 0"""
    try:
        return os.path.getmtime(filepath)
    except OSError:
        return 0

def run_backtest_script(iteration_idx, folder_name):
    """运行回测脚本，带错误检测和 result.json 新鲜度验证"""
    result_path = 'result.json'
    mtime_before = get_file_mtime(result_path)

    try:
        completed = subprocess.run(
            ["python", "backtest.py", str(iteration_idx), folder_name],
            check=True,
            capture_output=True,
            text=True,
            timeout=120
        )
        if completed.stdout.strip():
            print(f"  [backtest stdout] {completed.stdout.strip()[-200:]}")
    except subprocess.CalledProcessError as e:
        print(f"❌ 回测脚本执行失败 (exit code {e.returncode})")
        if e.stderr:
            print(f"  [stderr] {e.stderr.strip()[-300:]}")
        raise
    except subprocess.TimeoutExpired:
        print("❌ 回测脚本执行超时 (120s)")
        raise
    except FileNotFoundError:
        print("❌ 找不到 python 命令，请确认 Python 已安装并在 PATH 中")
        raise

    # 验证 result.json 确实被更新了
    mtime_after = get_file_mtime(result_path)
    if mtime_after <= mtime_before:
        raise RuntimeError(
            f"回测脚本完成但 result.json 未更新 (mtime before={mtime_before}, after={mtime_after})。"
            "可能回测脚本内部出错但未返回非零退出码。"
        )

def read_json(filepath):
    with open(filepath, 'r') as f:
        return json.load(f)

def write_json(filepath, data):
    with open(filepath, 'w') as f:
        json.dump(data, f, indent=4)

def extract_json_from_text(text):
    try:
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match: return json.loads(match.group(0))
        else: raise ValueError("未在模型回复中找到 JSON 结构")
    except Exception as e:
        raise ValueError(f"JSON 解析失败: {e}")

def optimize_loop(iterations):
    timestamp_folder = datetime.now().strftime("%Y%m%d%H%M%S")
    os.makedirs(timestamp_folder, exist_ok=True)

    print(f"\n🚀 Mimo AI 拟真环境调参引擎启动")
    print(f"📁 归档目录: ./{timestamp_folder}")
    print(f"📈 计划执行 {iterations} 轮\n")

    for i in range(iterations):
        current_iter = i + 1
        print(f"--- [第 {current_iter} 轮 / 共 {iterations} 轮] 正在回测... ---")

        run_backtest_script(iteration_idx=current_iter, folder_name=timestamp_folder)

        current_config = read_json('config.json')
        current_result = read_json('result.json')

        write_json(os.path.join(timestamp_folder, f"iter_{current_iter}_result.json"), current_result)
        write_json(os.path.join(timestamp_folder, f"iter_{current_iter}_config.json"), current_config)

        if i == iterations - 1:
            print("\n" + "="*50)
            print("🎉 调优完成！配置已保存在根目录 config.json。")
            break

        prompt = f"""
        你是一位顶级的加密货币合约量化专家。我正在优化指标"肥猫云层穿梭机"。
        目前的合约参数配置：
        {json.dumps(current_config, indent=2)}

        在 10000 USDT 初始本金下的【带真实手续费摩擦】回测成绩单：
        {json.dumps(current_result, indent=2)}

        【指标解读】：
        - totalReturn: 总收益率(%)
        - annualReturn: 年化收益率(%)，简单年化
        - maxDrawdown: 最大回撤(%)，负数表示
        - sharpeRatio: 夏普比率，风险调整后收益（越高越好，>1 可接受，>2 优秀）
        - winRate: 胜率(%)
        - profitFactor: 盈亏比，总盈利/总亏损（>1.5 较好）
        - totalTrades: 总交易次数
        - totalProfit: 绝对盈亏金额(U)
        - totalCommission: 累计手续费(U)
        - liquidatedCount: 爆仓次数

        【出场参数说明（与 Pine Script 对齐）】：
        - riskRewardRatio: 风险回报比，止盈距离 = 风险距离 * 此值（TP2=100%, TP1=60%）
        - trailingStopMultiplier: 追踪止损ATR倍数，止损 = entryPrice +/- 此值 * ATR 与 EMA34 的较优值
        - partialTakeProfit: 部分止盈比例(%)，达到 TP1 时平仓此比例
        - leverage: 杠杆倍数
        - margin_per_trade_percent: 每笔交易保证金占比(%)

        【调优任务（高收益实盘仿真策略）】：
        1. 防御爆仓：如果 `liquidatedCount` > 0，必须加大 `trailingStopMultiplier`（收紧止损）或降低 `leverage`。
        2. 克服手续费黑洞：如果 `profitFactor` < 1.2 且 `totalCommission` 占 `totalProfit` 比例高，说明手续费吞噬利润。加大 `riskRewardRatio` 抓更大趋势利润，同时调指标参数过滤震荡信号。
        3. 夏普比率优化：如果 `sharpeRatio` < 0，策略亏损或极不稳定，优先降风险。如果 0 < sharpe < 1，尝试优化入场信号质量（调指标参数）。
        4. 收益突围：如果策略盈利且夏普 > 1，目标是最大化 `totalReturn`。可调整 `margin_per_trade_percent` 和 `leverage` 组合，利用复利滚大收益。

        【输出要求】：
        请输出完整的纯 JSON 对象，必须包含原本 config.json 中的所有字段，不可遗漏。
        """

        print("🧠 Mimo 正在推演市场杠杆与手续费的博弈...")
        try:
            response = client.chat.completions.create(
                model=MODEL_NAME,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3
            )
            response_text = response.choices[0].message.content

            new_config = extract_json_from_text(response_text)
            write_json('config.json', new_config)
            print("✅ 参数已由 AI 更新，进入下一轮。\n")

        except Exception as e:
            print(f"❌ 解析出错: {e}")
            time.sleep(5)
            continue

if __name__ == "__main__":
    print("="*50)
    print("🐾 肥猫云层穿梭机 - 实盘级合约调优中心")
    print("="*50)
    try:
        user_input = input("请输入优化循环次数 (默认 10 次): ").strip()
        total_steps = 10 if user_input == "" else int(user_input)
        if total_steps <= 0: sys.exit()
        optimize_loop(iterations=total_steps)
    except Exception as e:
        print(f"\n👋 程序已停止: {e}")
