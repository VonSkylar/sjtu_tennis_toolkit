"""Entry point for ``python -m sjtu_tennis_toolkit``."""

from __future__ import annotations

import argparse
import sys


def main() -> None:
    parser = argparse.ArgumentParser(
        description="交我办网球场监控与抢场工具集 — SJTU Tennis Toolkit",
    )
    parser.add_argument(
        "--rush",
        action="store_true",
        help="启动网页版抢场器",
    )
    parser.add_argument(
        "--api-probe",
        action="store_true",
        help="只读探测学校接口字段（不提交订单）",
    )
    parser.add_argument(
        "--capture-order",
        action="store_true",
        help="抓包对比浏览器真实 ConfirmOrder 与我方载荷（拦截不提交）",
    )
    parser.add_argument(
        "--venue",
        choices=("east", "huxiaoming"),
        default="east",
        help="配合 --api-probe 或 --capture-order 使用，指定场馆（默认 east）",
    )
    args = parser.parse_args()

    if args.capture_order:
        from sjtu_tennis_toolkit.api.capture import run_capture_order
        sys.exit(run_capture_order(venue_key=args.venue))
    elif args.api_probe:
        from sjtu_tennis_toolkit.api.probe import run_api_probe
        sys.exit(run_api_probe(venue_key=args.venue))
    elif args.rush:
        from sjtu_tennis_toolkit.gui.rush_app import main as rush_main
        rush_main()
    else:
        from sjtu_tennis_toolkit.gui.browser_app import main as browser_main
        browser_main()


if __name__ == "__main__":
    main()
