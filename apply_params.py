import json
import re

def apply_config_to_pine():
    json_path = 'config.json'
    pine_in_path = 'source.pine'
    pine_out_path = 'optimized.pine'

    print("="*50)
    print("🛠️ 肥猫量化 - Pine Script 参数自动注入器")
    print("="*50)

    # 1. 读取最新的 AI 参数
    try:
        with open(json_path, 'r', encoding='utf-8') as f:
            config = json.load(f)
        print(f"✅ 成功读取 {json_path} (共 {len(config)} 个参数)")
    except FileNotFoundError:
        print(f"❌ 找不到 {json_path}，请先运行 AI 调优脚本。")
        return

    # 2. 读取原始的 Pine Script 源码
    try:
        with open(pine_in_path, 'r', encoding='utf-8') as f:
            pine_lines = f.readlines()
    except FileNotFoundError:
        print(f"❌ 找不到 {pine_in_path}！")
        print(f"⚠️ 请先在当前文件夹创建一个名为 '{pine_in_path}' 的文本文件，把你 TradingView 里的原版代码复制进去。")
        return

    # 3. 使用正则表达式精准替换参数
    new_lines = []
    replaced_count = 0
    
    for line in pine_lines:
        new_line = line
        for key, val in config.items():
            # 正则匹配逻辑：寻找 "变量名 = input.int(旧数字," 或 "变量名 = input.float(旧数字,"
            # 并保留前后的所有中文注释和其他限制条件
            pattern = rf"^(\s*{key}\s*=\s*input\.(?:int|float)\s*\(\s*)([^,\s]+)(.*)$"
            
            match = re.search(pattern, line)
            if match:
                # 将匹配到的第二部分（旧数字）替换为 config.json 里的新数字
                new_line = f"{match.group(1)}{val}{match.group(3)}\n"
                print(f"   🔄 替换: {key} -> {val}")
                replaced_count += 1
                break # 替换完成，跳出当前变量循环，处理下一行
                
        new_lines.append(new_line)

    # 4. 生成注入了新参数的代码文件
    with open(pine_out_path, 'w', encoding='utf-8') as f:
        f.writelines(new_lines)
        
    print("="*50)
    print(f"🎉 注入完成！成功替换了 {replaced_count} 个参数。")
    print(f"📂 请打开新生成的 '{pine_out_path}' 文件，全选复制，粘贴回 TradingView 即可！")

if __name__ == "__main__":
    apply_config_to_pine()