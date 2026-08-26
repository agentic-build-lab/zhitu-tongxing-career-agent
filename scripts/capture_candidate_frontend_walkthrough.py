from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


DEFAULT_URL = "http://127.0.0.1:4328/?demo=1&capture=1&page=dashboard"
CAPTURE_PAGE_IDS = {
    "今日工作台": "dashboard",
    "资料与证据": "evidence",
    "岗位与企业": "opportunities",
    "企业要求情报": "requirements",
    "简历工作室": "resumes",
    "面试与学习": "interview",
    "平台连接中心": "platforms",
}


def wait_until(page: Page, started_at: float, target_seconds: float) -> None:
    remaining = target_seconds - (time.perf_counter() - started_at)
    if remaining > 0:
        page.wait_for_timeout(round(remaining * 1000))


def smooth_scroll(page: Page, target: int, duration_ms: int = 1050) -> None:
    page.evaluate(
        """
        ([target, duration]) => new Promise((resolve) => {
          const start = window.scrollY;
          const distance = Math.max(0, Math.min(target, document.documentElement.scrollHeight - window.innerHeight)) - start;
          const began = performance.now();
          const tick = (now) => {
            const progress = Math.min(1, (now - began) / duration);
            const eased = progress < 0.5
              ? 4 * progress * progress * progress
              : 1 - Math.pow(-2 * progress + 2, 3) / 2;
            window.scrollTo(0, start + distance * eased);
            if (progress < 1) requestAnimationFrame(tick);
            else resolve();
          };
          requestAnimationFrame(tick);
        })
        """,
        [target, duration_ms],
    )


def navigate(page: Page, label: str) -> None:
    page_id = CAPTURE_PAGE_IDS.get(label)
    if page_id:
        base_url = page.url.split("?", 1)[0]
        page.goto(
            f"{base_url}?demo=1&capture=1&page={page_id}",
            wait_until="domcontentloaded",
            timeout=30_000,
        )
        page.locator(".app-shell").wait_for(state="visible", timeout=15_000)
        install_capture_safety(page)
    else:
        page.get_by_role("button", name=label, exact=True).evaluate("element => element.click()")
    page.evaluate("window.scrollTo(0, 0)")


def click_if_visible(page: Page, selector: str) -> bool:
    locator = page.locator(selector).first
    if locator.count() and locator.is_visible():
        locator.evaluate("element => element.click()")
        return True
    return False


def click_button_if_visible(page: Page, name: str) -> bool:
    for role in ("button", "tab"):
        locator = page.get_by_role(role, name=name, exact=True).first
        if locator.count() and locator.is_visible():
            locator.evaluate("element => element.click()")
            return True
    return False


def install_capture_safety(page: Page) -> None:
    page.add_style_tag(
        content="""
        html, body { scroll-behavior: auto !important; }
        body { background: #f4f6fa !important; }
        * { caret-color: transparent !important; }
        """
    )
    safety_script = """
        () => {
          const start = () => {
            if (!document.body) {
              document.addEventListener('DOMContentLoaded', start, { once: true });
              return;
            }
            if (window.__candidateCaptureSafetyInstalled) return;
            window.__candidateCaptureSafetyInstalled = true;
            const replacements = new Map([
              ['云序智能', '某目标企业'],
              ['AI Agent 工程师', '目标岗位'],
              ['王女士', '招聘联系人（已隐藏）'],
              ['陈先生', '招聘联系人（已隐藏）'],
              ['刘女士', '招聘联系人（已隐藏）'],
              ['赵先生', '招聘联系人（已隐藏）'],
            ]);
            const redact = (root) => {
              const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
              const nodes = [];
              while (walker.nextNode()) nodes.push(walker.currentNode);
              for (const node of nodes) {
                let value = node.nodeValue || '';
                for (const [from, to] of replacements) value = value.split(from).join(to);
                if (value !== node.nodeValue) node.nodeValue = value;
              }
              for (const pre of document.querySelectorAll('.application-draft-grid pre')) {
                const current = pre.textContent || '';
                const hidden = current.replace(/^#\\s+.*$/m, '# 姓名已隐藏');
                if (hidden !== current) pre.textContent = hidden;
              }
              for (const field of document.querySelectorAll('input, textarea')) {
                let value = field.value || '';
                for (const [from, to] of replacements) value = value.split(from).join(to);
                if (value !== field.value) field.value = value;
              }
            };
            redact(document.body);
            new MutationObserver((records) => {
              for (const record of records) {
                if (record.type === 'characterData') {
                  redact(record.target.parentNode || document.body);
                }
                for (const node of record.addedNodes) {
                  if (node.nodeType === Node.TEXT_NODE) redact(node.parentNode || document.body);
                  else if (node.nodeType === Node.ELEMENT_NODE) redact(node);
                }
              }
            }).observe(document.body, { childList: true, characterData: true, subtree: true });
          };
          start();
        }
        """
    page.add_init_script(script=f"({safety_script})()")
    page.evaluate(safety_script)


def run_walkthrough(page: Page) -> None:
    started_at = time.perf_counter()

    wait_until(page, started_at, 1.7)
    smooth_scroll(page, 470, 1050)
    wait_until(page, started_at, 3.8)
    smooth_scroll(page, 930, 1050)

    wait_until(page, started_at, 5.8)
    navigate(page, "资料与证据")
    wait_until(page, started_at, 6.8)
    smooth_scroll(page, 540, 1100)
    wait_until(page, started_at, 9.1)
    smooth_scroll(page, 1050, 1150)
    wait_until(page, started_at, 12.0)
    smooth_scroll(page, 1540, 1250)

    wait_until(page, started_at, 15.55)
    navigate(page, "岗位与企业")
    wait_until(page, started_at, 16.65)
    smooth_scroll(page, 520, 950)
    wait_until(page, started_at, 17.9)
    page.locator("button.company-360-row-entry").first.evaluate("element => element.click()")
    wait_until(page, started_at, 19.05)
    click_button_if_visible(page, "研究全景")
    wait_until(page, started_at, 21.05)
    click_button_if_visible(page, "业务与组织")
    wait_until(page, started_at, 23.25)
    click_button_if_visible(page, "风险与证据")
    wait_until(page, started_at, 25.45)
    click_button_if_visible(page, "岗位与要求")
    wait_until(page, started_at, 27.35)
    click_button_if_visible(page, "候选人决策")

    wait_until(page, started_at, 28.15)
    click_button_if_visible(page, "返回岗位列表")
    wait_until(page, started_at, 28.45)
    navigate(page, "企业要求情报")
    wait_until(page, started_at, 29.4)
    smooth_scroll(page, 470, 1050)
    wait_until(page, started_at, 31.7)
    smooth_scroll(page, 930, 1100)
    wait_until(page, started_at, 34.15)
    smooth_scroll(page, 1450, 1200)

    wait_until(page, started_at, 37.0)
    navigate(page, "简历工作室")
    wait_until(page, started_at, 38.35)
    tabs = page.locator(".resume-document-tabs button")
    if tabs.count() > 1:
        tabs.nth(1).evaluate("element => element.click()")
        install_capture_safety(page)
    wait_until(page, started_at, 39.75)
    smooth_scroll(page, 500, 1050)
    wait_until(page, started_at, 42.15)
    smooth_scroll(page, 920, 1100)

    wait_until(page, started_at, 45.1)
    navigate(page, "面试与学习")
    wait_until(page, started_at, 46.0)
    click_if_visible(page, ".interview-advanced-workspace > summary")
    wait_until(page, started_at, 46.75)
    smooth_scroll(page, 520, 1050)
    wait_until(page, started_at, 48.35)
    smooth_scroll(page, 980, 1050)
    wait_until(page, started_at, 50.1)
    click_if_visible(page, ".interview-evidence-list button")

    wait_until(page, started_at, 51.75)
    navigate(page, "平台连接中心")
    wait_until(page, started_at, 52.8)
    smooth_scroll(page, 420, 1000)
    wait_until(page, started_at, 54.6)
    click_if_visible(page, ".platform-card button")
    wait_until(page, started_at, 56.5)
    smooth_scroll(page, 860, 1100)

    wait_until(page, started_at, 59.65)
    navigate(page, "今日工作台")
    wait_until(page, started_at, 60.8)
    smooth_scroll(page, 420, 1050)
    wait_until(page, started_at, 63.15)
    smooth_scroll(page, 850, 1100)
    wait_until(page, started_at, 65.65)
    smooth_scroll(page, 1270, 1150)
    wait_until(page, started_at, 68.2)
    smooth_scroll(page, 760, 1050)
    wait_until(page, started_at, 70.25)


def main() -> int:
    parser = argparse.ArgumentParser(description="Record a stable, purposeful walkthrough of the candidate frontend.")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    video_dir = output_dir / "raw"
    video_dir.mkdir(exist_ok=True)

    timing: dict[str, float | str] = {"url": args.url}
    overall_started = time.perf_counter()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=1,
            record_video_dir=str(video_dir),
            record_video_size={"width": 1920, "height": 1080},
            color_scheme="light",
            reduced_motion="no-preference",
            locale="zh-CN",
        )
        page = context.new_page()
        page.add_init_script("localStorage.setItem('candidate_web_density', 'comfortable')")
        page.goto(args.url, wait_until="networkidle", timeout=30_000)
        page.locator(".app-shell").wait_for(state="visible", timeout=15_000)
        install_capture_safety(page)
        page.evaluate("window.scrollTo(0, 0)")
        timing["walkthrough_video_offset_seconds"] = round(time.perf_counter() - overall_started, 3)
        run_walkthrough(page)
        timing["walkthrough_duration_seconds"] = 70.25
        raw_path = Path(page.video.path())
        page.close()
        context.close()
        browser.close()

    final_raw_path = output_dir / "candidate_frontend_walkthrough_raw.webm"
    raw_path.replace(final_raw_path)
    timing["raw_video"] = str(final_raw_path)
    timing["total_elapsed_seconds"] = round(time.perf_counter() - overall_started, 3)
    (output_dir / "capture_timing.json").write_text(
        json.dumps(timing, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(timing, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
