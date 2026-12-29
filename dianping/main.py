import argparse
import sys
from pathlib import Path
from loguru import logger

from crawler.app import DeviceConnectionError
from crawler.batch import run_batch
from crawler.runner import run_shop


def parse_args():
    p = argparse.ArgumentParser(description="通过已授权的 Android 设备采集大众点评中评和差评。")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--shop", type=str.strip, help="单店采集，建议填写含分店名的完整店名")
    mode.add_argument("--task-file", type=Path, metavar="FILE", help="逐行采集 UTF-8 名单里的商家")
    p.add_argument("--device", help="adb devices -l 中的设备序列号")
    p.add_argument("--months", type=int, default=6, help="保留最近几个月的评论，默认 6 个月")
    p.add_argument("--all", action="store_true", help="采集全部日期，忽略 --months")
    p.add_argument("--out", type=Path, help="单店结果路径，默认 output/店名.json")
    p.add_argument("--resume", type=Path, metavar="FILE", help="单店模式从已有评论 JSON 续跑，并保留原文件")
    p.add_argument("--debug", action="store_true", help="显示页面文件路径、长评处理过程和异常堆栈")
    args = p.parse_args()
    if args.shop == "":
        p.error("--shop 不能为空。")
    if args.months < 0:
        p.error("--months 不能为负数。")
    if args.task_file is not None and (args.out is not None or args.resume is not None):
        p.error("--out 和 --resume 用于 --shop 模式。批处理自动管理各店的输出和续跑进度。")
    return args


def main():
    args = parse_args()
    logger.remove()
    if args.debug:
        logger.add(sys.stderr, level="DEBUG")
    else:
        logger.add(sys.stderr, level="INFO", format="{time:HH:mm:ss} | {message}", backtrace=False, diagnose=False)

    try:
        if args.task_file is not None:
            return run_batch(args.task_file, device=args.device, months=args.months, ignore_time=args.all,
                             debug=args.debug)
        logger.info("开始处理「{}」", args.shop)
        result = run_shop(args.shop, device=args.device, months=args.months, ignore_time=args.all,
                          out=args.out, resume=args.resume, debug=args.debug)
        if result.exit_code == 0:
            logger.info("「{}」完成，{} 条，{}", args.shop, result.count, result.path)
        else:
            saved = f"。已保存 {result.count - result.pending} 条完整评论，续跑进度 {result.path}" if result.path else ""
            logger.warning("「{}」{}{}", args.shop, result.error or "采集已中断", saved)
        return result.exit_code
    except KeyboardInterrupt:
        logger.warning("已中断。")
        return 130
    except (DeviceConnectionError, ValueError, OSError) as e:
        logger.opt(exception=args.debug).error("{}", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
