"""Dump current screen UI to inspect real resourceIds.

Usage:
    python dump_ui.py --device emulator-5554
"""
import argparse
from pathlib import Path

import uiautomator2 as u2
from lxml import etree


def main():
    p = argparse.ArgumentParser(description="导出当前 Android 页面结构，文件可能含个人信息。")
    p.add_argument("--device", help="adb devices -l 中的设备序列号")
    p.add_argument("--out", type=Path, default=Path("output/screen_dump.xml"), help="保存 XML 的路径")
    args = p.parse_args()

    d = u2.connect(args.device) if args.device else u2.connect()
    xml = d.dump_hierarchy()

    content = xml.encode("utf-8")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(content)
    print(f"已保存到 {args.out}（{len(content)} 字节）")

    print("\n--- 控件 ID 和文本 ---")
    for node in etree.fromstring(content).iter("node"):
        rid, txt = node.get("resource-id", ""), node.get("text", "")
        if txt or rid:
            print(f"  {rid:50s} | {txt[:40]}")


if __name__ == "__main__":
    main()
