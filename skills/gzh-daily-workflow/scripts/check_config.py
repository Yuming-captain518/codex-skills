# -*- coding: utf-8 -*-
"""
配置引导辅助脚本 - 验证各项配置是否可用
用法:
  python check_config.py --weflow 5031 TOKEN          # 验证 WeFlow
  python check_config.py --dajiala JZLxxx              # 验证 dajiala 余额
  python check_config.py --lark                        # 获取飞书 open_id
  python check_config.py --all                         # 从 config.json 读取并验证全部
"""
import json, urllib.request, urllib.parse, os, argparse, sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(SCRIPT_DIR, "config.json")

def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_config(config):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)
    print(f"配置已保存到 {CONFIG_PATH}")

def check_weflow(port, token):
    """验证 WeFlow 连通性"""
    base = f"http://127.0.0.1:{port}/api/v1"
    headers = {"Authorization": f"Bearer {token}"}

    # 1. health check
    try:
        req = urllib.request.Request(f"{base}/health", headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("status") != "ok":
                print(f"❌ WeFlow health 异常: {data}")
                return False
            print("✅ WeFlow health 正常")
    except Exception as e:
        print(f"❌ WeFlow 连接失败（端口 {port}）: {e}")
        print("   请确认 WeFlow 客户端已启动")
        return False

    # 2. token validation
    try:
        req = urllib.request.Request(f"{base}/contacts?limit=1", headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("success"):
                print("✅ WeFlow token 有效")
                return True
            else:
                print(f"❌ WeFlow token 无效: {data}")
                return False
    except Exception as e:
        print(f"❌ WeFlow token 验证失败: {e}")
        return False

def check_dajiala(key):
    """验证 dajiala API key 并查询余额"""
    # 用 article_detail 接口查一篇已知文章的余额（不实际查询，用 post_condition 查一个号）
    url = "https://www.dajiala.com/fbmain/monitor/v3/post_condition"
    payload = json.dumps({"name": "__WECHAT_ACCOUNT_11__", "key": key}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            code = data.get("code")
            remain = data.get("remain_money")
            if code == 20001:
                print(f"❌ dajiala 余额不足，请充值")
                return False
            elif code == 0:
                print(f"✅ dajiala key 有效，余额: {remain} 元")
                return True
            else:
                print(f"❌ dajiala 返回异常: code={code}, msg={data.get('msg','')}")
                return False
    except Exception as e:
        print(f"❌ dajiala 连接失败: {e}")
        return False

def check_lark():
    """获取飞书 open_id"""
    import subprocess
    try:
        result = subprocess.run(
            ["lark-cli", "api", "GET", "/open-apis/authen/v1/user_info"],
            capture_output=True, text=True, timeout=10
        )
        data = json.loads(result.stdout)
        if data.get("ok"):
            user = data.get("data", {})
            print(f"✅ 飞书登录正常")
            print(f"   姓名: {user.get('name')}")
            print(f"   open_id: {user.get('open_id')}")
            return user.get("open_id")
        else:
            print(f"❌ 飞书未登录: {data}")
            print("   请运行: lark-cli auth login")
            return None
    except FileNotFoundError:
        print("❌ lark-cli 未安装")
        print("   请运行: npm install -g lark-cli")
        return None
    except Exception as e:
        print(f"❌ 飞书验证失败: {e}")
        return None

def check_node_playwright():
    """检查 Node.js 和 Playwright"""
    import subprocess

    # 检查 node
    try:
        result = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=5)
        print(f"✅ Node.js: {result.stdout.strip()}")
    except:
        print("❌ Node.js 不可用")
        return False

    # 检查 playwright
    workspace = os.path.expanduser("~/.workbuddy/binaries/node/workspace/node_modules/playwright")
    if os.path.exists(workspace):
        print(f"✅ Playwright 已安装: {workspace}")
        return True
    else:
        print("⚠️  Playwright 未安装")
        print("   安装命令: cd ~/.workbuddy/binaries/node/workspace && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install playwright")
        return False

def main():
    parser = argparse.ArgumentParser(description="公众号工作流配置验证")
    parser.add_argument("--weflow", nargs=2, metavar=("PORT", "TOKEN"), help="验证 WeFlow")
    parser.add_argument("--dajiala", metavar="KEY", help="验证 dajiala key")
    parser.add_argument("--lark", action="store_true", help="获取飞书 open_id")
    parser.add_argument("--node", action="store_true", help="检查 Node.js + Playwright")
    parser.add_argument("--all", action="store_true", help="从 config.json 读取并验证全部")
    args = parser.parse_args()

    if args.all:
        config = load_config()
        if not config.get("configured"):
            print("⚠️  尚未完成配置，请先运行配置引导")
            sys.exit(1)
        print("=" * 50)
        print("验证所有配置...")
        print("=" * 50)
        ok = True
        if config.get("weflow_port") and config.get("weflow_token"):
            print("\n[1/4] WeFlow")
            ok &= check_weflow(config["weflow_port"], config["weflow_token"])
        if config.get("dajiala_key"):
            print("\n[2/4] dajiala")
            ok &= check_dajiala(config["dajiala_key"])
        if config.get("lark_open_id"):
            print("\n[3/4] 飞书")
            oid = check_lark()
            ok &= (oid is not None)
        print("\n[4/4] Node.js + Playwright")
        ok &= check_node_playwright()
        print("\n" + "=" * 50)
        print("✅ 全部通过" if ok else "❌ 有配置项未通过，请检查")
        sys.exit(0 if ok else 1)

    if args.weflow:
        check_weflow(int(args.weflow[0]), args.weflow[1])
    if args.dajiala:
        check_dajiala(args.dajiala)
    if args.lark:
        check_lark()
    if args.node:
        check_node_playwright()

if __name__ == "__main__":
    main()
