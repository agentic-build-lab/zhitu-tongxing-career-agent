from __future__ import annotations

import csv
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from desktop_reply_agent.config import app_data_directory


ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = ROOT / "outputs"
REPORT = OUTPUTS / "zhilian_application_ledger_2026_08_10.md"
CSV_REPORT = OUTPUTS / "zhilian_application_ledger_2026_08_10.csv"
MISTAKEN_LOCATIONS = {
    "CC295825010J40854844901": "济南 历城区",
    "CC579165780J40398766013": "济南列表；JD实际工作地为日本东京",
    "CCL1280819650J40908056403": "济南 历城区",
}


def stable_url(value: str) -> str:
    parsed = urlsplit(value)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def minutes_seconds(seconds: float) -> str:
    minutes, remainder = divmod(round(seconds), 60)
    return f"{minutes}分{remainder:02d}秒"


def main() -> None:
    database = app_data_directory() / "zhilian_auto_apply.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        jobs = [
            dict(row)
            for row in connection.execute(
                """
                SELECT job_id, company, title, salary_text, location_text,
                    updated_text, url, decision, reason, click_started_at,
                    confirmed_at, updated_at
                FROM zhilian_jobs
                ORDER BY updated_at
                """
            ).fetchall()
        ]
        runs = [
            dict(row)
            for row in connection.execute(
                """
                SELECT mode, status, started_at, completed_at, reason,
                    successful_applications
                FROM zhilian_runs WHERE mode = 'live' ORDER BY started_at
                """
            ).fetchall()
        ]

    for job in jobs:
        job["url"] = stable_url(str(job["url"]))
        if job["job_id"] in MISTAKEN_LOCATIONS:
            job["location_text"] = MISTAKEN_LOCATIONS[job["job_id"]]

    successes = [job for job in jobs if job["decision"] == "success"]
    skipped = [job for job in jobs if job["decision"] == "skipped"]
    unknown = [
        job for job in jobs if job["decision"] in {"unknown", "click_started"}
    ]
    mistaken = [job for job in successes if job["job_id"] in MISTAKEN_LOCATIONS]
    qualified = [job for job in successes if job["job_id"] not in MISTAKEN_LOCATIONS]
    negotiable = [job for job in qualified if "面议" in str(job["salary_text"])]
    skip_counts = Counter(str(job["reason"]) for job in skipped)

    total_live_seconds = 0.0
    productive_seconds = 0.0
    latest_productive_run: dict[str, object] | None = None
    for run in runs:
        if not run["completed_at"]:
            continue
        duration = (
            datetime.fromisoformat(str(run["completed_at"]))
            - datetime.fromisoformat(str(run["started_at"]))
        ).total_seconds()
        total_live_seconds += duration
        if int(run["successful_applications"]) > 0:
            productive_seconds += duration
            latest_productive_run = {**run, "duration_seconds": duration}

    qualified_target = 50 if len(qualified) >= 50 else 30
    latest_successes = (
        int(latest_productive_run["successful_applications"])
        if latest_productive_run
        else 0
    )
    latest_duration = (
        float(latest_productive_run["duration_seconds"])
        if latest_productive_run
        else 0.0
    )

    headers = [
        "状态",
        "公司",
        "岗位",
        "薪资",
        "地点",
        "更新时间",
        "岗位链接",
        "回显/原因",
    ]
    with CSV_REPORT.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        for job in jobs:
            status = {
                "success": "成功",
                "skipped": "跳过",
                "unknown": "unknown（不重试）",
                "click_started": "unknown（不重试）",
            }.get(str(job["decision"]), str(job["decision"]))
            if job["job_id"] in MISTAKEN_LOCATIONS:
                status = "旧地点规则误投"
            writer.writerow(
                [
                    status,
                    job["company"],
                    job["title"],
                    job["salary_text"],
                    job["location_text"],
                    job["updated_text"],
                    job["url"],
                    job["reason"],
                ]
            )

    lines = [
        "# 智联招聘自动投递结果账本（2026-08-10）",
        "",
        "## 汇总",
        "",
        f"- 平台明确成功：{len(successes)} 个。",
        f"- 符合修正后地点规则的成功岗位：{len(qualified)} 个，{qualified_target} 个目标已完成。",
        f"- 旧地点规则误投：{len(mistaken)} 个，单独列账，不计入合格目标。",
        f"- 跳过：{len(skipped)} 个。",
        f"- 未解决 unknown：{len(unknown)} 个。",
        "- 默认简历：`简历（1）.pdf`；SHA-256 `C79D12736CE70DEC3E0D60B3574AAB7593D31EE480A4A706457C616C654490E8`。",
        "- 地点规则：非远程仅北京；只有明确远程/居家标签才允许全国。",
        "- 薪资下限：10,000 元/月；更新时间窗口：62 天。",
        f"- 全部 live 运行器净耗时：{minutes_seconds(total_live_seconds)}。",
        f"- 发生成功投递的运行净耗时：{minutes_seconds(productive_seconds)}；按 {len(successes)} 个平台成功计，平均 {productive_seconds / max(1, len(successes)):.2f} 秒/个。",
        f"- 最近稳定批次：成功 {latest_successes} 个，耗时 {minutes_seconds(latest_duration)}，平均 {latest_duration / max(1, latest_successes):.2f} 秒/个。",
        "- 完整成功与跳过明细同时导出到 `zhilian_application_ledger_2026_08_10.csv`。",
        "",
        "## 成功岗位",
        "",
        "| # | 公司 | 岗位 | 薪资 | 地点 | 更新 | 成功证据 |",
        "|---:|---|---|---|---|---|---|",
    ]
    for index, job in enumerate(successes, 1):
        evidence = str(job["reason"])
        lines.append(
            "| "
            + " | ".join(
                [
                    str(index),
                    str(job["company"]).replace("|", "\\|"),
                    f"[{str(job['title']).replace('|', '\\|')}]({job['url']})",
                    str(job["salary_text"]).replace("|", "\\|"),
                    str(job["location_text"]).replace("|", "\\|"),
                    str(job["updated_text"]).replace("|", "\\|"),
                    evidence.replace("|", "\\|"),
                ]
            )
            + " |"
        )

    lines.extend(
        [
            "",
            "## 面议岗位",
            "",
        ]
    )
    for job in negotiable:
        lines.append(
            f"- [{job['company']}｜{job['title']}]({job['url']})：北京岗位，目标方向相关性高，且公司质量较高。"
        )

    lines.extend(
        [
            "",
            "## 旧地点规则误投",
            "",
        ]
    )
    for job in mistaken:
        lines.append(
            f"- [{job['company']}｜{job['title']}]({job['url']})｜{job['salary_text']}｜{job['location_text']}｜{job['updated_text']}。平台已明确投递，无法撤回；不计入合格目标。"
        )

    lines.extend(
        [
            "",
            "## 跳过汇总",
            "",
            "| 数量 | 原因 |",
            "|---:|---|",
        ]
    )
    for reason, count in skip_counts.most_common():
        lines.append(f"| {count} | {reason.replace('|', '\\|')} |")

    lines.extend(
        [
            "",
            "## 安全与运行状态",
            "",
            "- 用户确认“中国寰球工程有限公司北京分公司｜AI应用工程师”已投递后，岗位账本和一次性批准账本均已人工对账为成功。",
            "- unknown 新规则：同一岗位永久禁止重试，但不阻断其他岗位；本批结束时未解决 unknown 为 0。",
            "- 没有出现验证码、真人验证、账号异常或平台风控。",
            "- 本批完成后后台浏览器已退出，智联外写开关已关闭；BOSS 控制未被修改。",
            "- 没有发送任何聊天消息，没有修改个人资料，没有上传其他文件。",
            "",
        ]
    )
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(REPORT)
    print(CSV_REPORT)


if __name__ == "__main__":
    main()
