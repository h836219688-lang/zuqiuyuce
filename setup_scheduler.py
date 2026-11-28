# -*- coding: utf-8 -*-
"""
配置 Windows 任务计划: 每 30 分钟自动运行赛前分析, 结果推送企业微信。

用法:
  python setup_scheduler.py          # 创建任务(每30分钟)
  python setup_scheduler.py --hours 1 --minutes 30   # 自定义间隔
  python setup_scheduler.py --remove # 删除任务

任务行为: 每 interval 分钟运行 pre_match.py --hours N, 输出写日志文件。
"""
import os
import subprocess
import sys

TASK_NAME = "FootballPredictionPush"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PYTHON = sys.executable
PRE_MATCH = os.path.join(SCRIPT_DIR, "pre_match.py")
LOG_FILE = os.path.join(SCRIPT_DIR, "scheduler.log")


def create_task(hours=1, minutes=30):
    # 命令: cd 到目录 && python pre_match.py --hours N >> log
    cmd = (f'cmd /c "cd /d "{SCRIPT_DIR}" && "{PYTHON}" '
           f'"{PRE_MATCH}" --hours {hours} >> "{LOG_FILE}" 2>&1"')
    args = [
        "schtasks", "/Create", "/F", "/TN", TASK_NAME,
        "/SC", "MINUTE", "/MO", str(minutes),
        "/TR", cmd,
    ]
    print("执行:", " ".join(args))
    r = subprocess.run(args, capture_output=True, text=True, shell=True)
    print(r.stdout or r.stderr)
    if r.returncode == 0:
        print(f"\n✅ 任务已创建: 每 {minutes} 分钟自动运行赛前分析({hours} 小时窗口)")
        print(f"   日志文件: {LOG_FILE}")
        print("   可运行 python setup_scheduler.py --run 立即测试一次")
    else:
        print("\n⚠️ 创建可能失败, 请查看上方输出")


def run_now():
    cmd = (f'cmd /c "cd /d "{SCRIPT_DIR}" && "{PYTHON}" '
           f'"{PRE_MATCH}" --hours 1 >> "{LOG_FILE}" 2>&1"')
    print("立即运行一次任务...")
    subprocess.Popen(cmd, shell=True)
    print("已触发, 结果会追加到 scheduler.log, 稍后查看企业微信群")


def remove_task():
    subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME],
                   capture_output=True, text=True, shell=True)
    print(f"已删除任务 {TASK_NAME}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--remove" in args:
        remove_task()
    elif "--run" in args:
        run_now()
    else:
        hours = 1
        minutes = 30
        if "--hours" in args:
            hours = int(args[args.index("--hours") + 1])
        if "--minutes" in args:
            minutes = int(args[args.index("--minutes") + 1])
        create_task(hours, minutes)
