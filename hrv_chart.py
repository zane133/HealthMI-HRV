"""Download Mi Fitness sleep HRV and plot it by wake date."""

import argparse
import asyncio
import json
import logging
import math
import os
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from getpass import getpass
from pathlib import Path
from statistics import fmean

REGIONS = ("cn", "ru", "de", "i2", "sg", "us")
CHINA_TIME = timezone(timedelta(hours=8))
DAY = timedelta(days=1)
ROLLING_DAYS = 7


@dataclass(frozen=True)
class SleepHRV:
    milliseconds: float
    source: str
    duration: float
    wake_timestamp: float


def positive_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def first_timestamp(payload, fallback, *keys):
    for key in keys:
        timestamp = positive_number(payload.get(key))
        if timestamp is not None:
            return timestamp
    return positive_number(fallback)


def daily_hrv(records, start, end, fallback_tz):
    """Keep the longest non-nap sleep with HRV for each local wake date."""
    nights = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        payload = record.get("value")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                continue
        if not isinstance(payload, dict) or str(payload.get("is_nap")).lower() in {"true", "1"}:
            continue

        source = "avg_hrv"
        milliseconds = positive_number(payload.get(source))
        if milliseconds is None:
            source = "hrv_median"
            milliseconds = positive_number(payload.get(source))
        if milliseconds is None:
            continue

        record_time = record.get("time")
        bedtime = first_timestamp(payload, record_time, "bedtime", "device_bedtime", "bed_timestamp")
        wake = first_timestamp(payload, record_time, "wake_up_time", "device_wake_up_time", "out_bed_timestamp")
        if bedtime is None or wake is None or wake <= bedtime:
            continue
        try:
            record_tz = timezone(timedelta(seconds=int(record.get("zone_offset"))))
        except (TypeError, ValueError, OverflowError):
            record_tz = fallback_tz
        try:
            day = datetime.fromtimestamp(wake, record_tz).date()
        except (ValueError, OverflowError, OSError):
            continue
        if not start <= day <= end:
            continue

        candidate = SleepHRV(milliseconds, source, wake - bedtime, wake)
        current = nights.get(day)
        if current is None or (candidate.duration, candidate.source == "avg_hrv", wake) > (
            current.duration, current.source == "avg_hrv", current.wake_timestamp
        ):
            nights[day] = candidate
    return nights


def prompt_pass_token():
    prompt = "粘贴小米账号 Cookie 的 passToken："
    if sys.platform != "win32":
        return getpass(prompt)

    try:
        from tkinter import TclError, Tk, simpledialog
    except ImportError:
        return getpass(prompt)

    try:
        root = Tk()
    except TclError:
        return getpass(prompt)

    try:
        root.withdraw()
        token = simpledialog.askstring(
            "小米运动健康登录", f"{prompt}\n按 Ctrl+V 粘贴，然后按回车。", parent=root, show="*"
        )
    finally:
        root.destroy()
    if token is None:
        raise RuntimeError("已取消输入 passToken。")
    return token


def credentials():
    user_id = os.getenv("MI_FITNESS_USER_ID", "").strip()
    token = os.getenv("MI_FITNESS_PASS_TOKEN", "").strip()
    if not (user_id and token) and not sys.stdin.isatty():
        raise RuntimeError("请在交互终端输入凭据，或设置 MI_FITNESS_USER_ID 和 MI_FITNESS_PASS_TOKEN。")
    user_id = user_id or input("小米账号 Cookie 的 userId: ").strip()
    token = token or prompt_pass_token().strip()
    if not user_id or not token:
        raise RuntimeError("需要 userId 和 passToken。")
    if user_id.startswith("userId=") or token.startswith("passToken=") or any(
        character in user_id + token for character in (";", "\r", "\n")
    ):
        raise RuntimeError("请分别粘贴 Cookie 的 Value 列内容，去掉 userId=、passToken= 等名称。")
    return user_id, token


async def fetch_sleep(region, start, end, qr_login=False):
    try:
        from mi_fitness_mcp.adapters.mi_fitness_cloud import MiFitnessAuthenticationError

        from mi_fitness_login import SleepCloudAdapter
    except ImportError as exc:
        raise RuntimeError("请先运行 python -m pip install -r requirements.txt。") from exc

    user_id, token = (None, None) if qr_login else credentials()
    # The adapter's login error may contain a session URL. Keep it out of the terminal.
    logger = logging.getLogger("mi_fitness_mcp.adapters.mi_fitness_cloud")
    was_disabled = logger.disabled
    logger.disabled = True
    adapter = SleepCloudAdapter(user_id=user_id, pass_token=token, region=region)
    try:
        if qr_login:
            await adapter.connect_qr()
        elif not await adapter.connect():
            raise RuntimeError(adapter.login_problem or "小米登录初始化失败。请检查本地网络和 Python 依赖。")
        # The API's record date can differ from the local wake date.
        first_day = (start - DAY).isoformat()
        last_day = (end + DAY).isoformat()
        try:
            return await adapter._fetch_key("sleep", first_day, last_day)
        except MiFitnessAuthenticationError as exc:
            raise RuntimeError("小米健康接口拒绝了会话。请重新授权，可使用 --qr-login。") from exc
        except RuntimeError as exc:
            raise RuntimeError("睡眠接口读取失败。请检查网络和小米运动健康账号地区。") from exc
    finally:
        logger.disabled = was_disabled
        await adapter.close()


def demo_records(start, end, tz):
    values = [57, 61, 59, 63, 62, 64, 66, 67, 62, 65, 64, 69, 66, 65, 61, 59, 57,
              60, None, 58, 62, 60, 63, 65, 66, 64, 68, 69, 67, 70, 66, 72, 68, 71, 73, 76]
    records = []
    for index in range((end - start).days + 1):
        value = values[index % len(values)]
        wake = int(datetime.combine(start + index * DAY, time(7, 30), tz).timestamp())
        field = "hrv_median" if index % len(values) == 23 else "avg_hrv"
        records.append({"time": wake, "value": {"bedtime": wake - 8 * 3600, field: value}})
    return records


def save_report(nights, start, end, output, demo):
    daily_averages = {day: night.milliseconds for day, night in nights.items() if night.source == "avg_hrv"}
    days = []
    for index in range((end - start).days + 1):
        day = start + index * DAY
        night = nights.get(day)
        window = (day - offset * DAY for offset in range(ROLLING_DAYS))
        recent = [daily_averages[day_in_window] for day_in_window in window if day_in_window in daily_averages]
        days.append({
            "date": day.isoformat(),
            "value": night.milliseconds if night else None,
            "source": night.source if night else None,
            "rolling": round(fmean(recent), 1) if day in daily_averages else None,
            "count": len(recent),
        })

    template = Path(__file__).with_name("hrv_report_template.html").read_text(encoding="utf-8")
    data = json.dumps({"demo": demo, "days": days}, ensure_ascii=False, allow_nan=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(template.replace("__HRV_REPORT_DATA__", data.replace("<", "\\u003c"), 1), encoding="utf-8")


def save_chart(nights, start, end, output, demo):
    from matplotlib import dates as mdates
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    days = [start + index * DAY for index in range((end - start).days + 1)]
    averages = {day: night.milliseconds for day, night in nights.items() if night.source == "avg_hrv"}
    medians = sorted(
        (day, night.milliseconds) for day, night in nights.items() if night.source == "hrv_median"
    )

    figure = Figure(figsize=(10.4, 5.4), layout="constrained", facecolor="#f5f8fb")
    figure.get_layout_engine().set(w_pad=0.18, h_pad=0.14)
    FigureCanvasAgg(figure)
    axis = figure.subplots()
    axis.set_facecolor("white")
    figure.suptitle("Sleep HRV trend", fontsize=21, weight="bold", color="#142942")
    source = "DEMO · Synthetic data" if demo else "Mi Fitness cloud"
    axis.set_title(f"{source}  |  {start:%Y-%m-%d} to {end:%Y-%m-%d}  |  "
                   f"{len(nights)}/{len(days)} nights", pad=12, fontsize=10, color="#40566e")
    if averages:
        axis.plot(days, [averages.get(day, math.nan) for day in days],
                  color="#066f79", linewidth=2.2, marker="o", markersize=5,
                  label="Sleep average (avg_hrv)")
    if medians:
        dates, values = zip(*medians)
        axis.scatter(dates, values, color="#a6491b", marker="D", s=32,
                     label="Sleep median (fallback)", zorder=3)
    if len(days) <= 60:
        locator = mdates.DayLocator(interval=math.ceil(len(days) / 8))
    else:
        locator = mdates.AutoDateLocator(minticks=3, maxticks=9)
    axis.xaxis.set_major_locator(locator)
    axis.xaxis.set_major_formatter(mdates.DateFormatter("%m-%d" if len(days) <= 365 else "%Y-%m"))
    axis.set_xlim(mdates.date2num(start) - 0.5, mdates.date2num(end) + 0.5)
    axis.set_xlabel("Wake date")
    axis.set_ylabel("HRV (ms)")
    axis.grid(axis="y", color="#e1e8ef", linewidth=0.9)
    axis.set_axisbelow(True)
    axis.spines[["top", "right"]].set_visible(False)
    axis.spines[["bottom", "left"]].set_color("#b8c8d6")
    axis.tick_params(colors="#40566e")
    axis.legend(loc="best", framealpha=0.95, edgecolor="#e1e8ef")
    axis.margins(y=0.22)
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, format="png", dpi=160)


def main():
    parser = argparse.ArgumentParser(description="从小米运动健康云端获取睡眠 HRV，默认生成离线 HTML 报告。")
    parser.add_argument("--region", choices=REGIONS, default="cn", help="小米运动健康账号地区，默认 cn")
    parser.add_argument("--days", type=int, default=30, help="查询天数，含结束日，默认 30")
    parser.add_argument("--end", type=date.fromisoformat, help="结束日期 YYYY-MM-DD，默认今天")
    parser.add_argument("--output", type=Path, help="输出路径，默认 hrv.html。指定 .png 可导出静态图")
    parser.add_argument("--demo", action="store_true", help="使用模拟数据，无需登录，默认输出 hrv_demo.html")
    parser.add_argument("--qr-login", action="store_true", help="用米家 App 扫码授权，无需手动复制 Cookie")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days 必须大于 0。")
    tz = CHINA_TIME if args.region == "cn" else UTC
    end = args.end or datetime.now(tz).date()
    output = args.output or Path("hrv_demo.html" if args.demo else "hrv.html")
    extension = output.suffix.lower()
    if extension not in {".html", ".png"}:
        parser.error("--output 请输入 .html 或 .png 文件路径。")
    try:
        start = end - (args.days - 1) * DAY
        fetch_start = start - (ROLLING_DAYS - 1) * DAY if extension == ".html" else start
    except OverflowError:
        parser.error("查询日期超出支持范围。")
    if fetch_start == date.min or end == date.max:
        parser.error("查询日期必须为前后各留出一天。")

    try:
        records = demo_records(fetch_start, end, tz) if args.demo else asyncio.run(
            fetch_sleep(args.region, fetch_start, end, qr_login=args.qr_login)
        )
        nights = daily_hrv(records, fetch_start, end, tz)
        visible_nights = sum(start <= day <= end for day in nights)
        if not visible_nights:
            raise RuntimeError(f"{start} 到 {end} 没有可绘制的睡眠 HRV。可在小米运动健康里检查该日期的睡眠 HRV 和云端同步状态。")
        save_output = save_report if extension == ".html" else save_chart
        save_output(nights, start, end, output, args.demo)
    except ModuleNotFoundError as exc:
        parser.exit(1, f"缺少依赖 {exc.name}，请运行 python -m pip install -r requirements.txt。\n")
    except (RuntimeError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"已保存 {visible_nights} 晚的 HRV 报告到 {output.resolve()}")


if __name__ == "__main__":
    main()
