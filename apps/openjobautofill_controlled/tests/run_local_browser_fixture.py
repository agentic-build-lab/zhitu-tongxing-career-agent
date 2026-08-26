from __future__ import annotations

import json
from pathlib import Path

from playwright.sync_api import sync_playwright


WORKSPACE = Path(__file__).resolve().parents[3]
EXTENSION = WORKSPACE / "apps" / "openjobautofill_controlled"
FIXTURE = EXTENSION / "tests" / "fixtures" / "standard_application_form.html"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")


PROFILE = {
    "schemaVersion": 2,
    "updatedAt": "2026-08-19T00:00:00Z",
    "sections": {
        "basic": {
            "key": "basic",
            "title": "基本信息",
            "kind": "simple",
            "values": {
                "姓名": "本地测试用户",
                "邮箱": "demo@example.com",
                "现居住城市": "济南市",
                "最高学历": "本科",
            },
            "custom": [],
        }
    },
}


def main() -> None:
    if not CHROME.is_file():
        raise RuntimeError(f"Chrome not found: {CHROME}")

    profile_json = json.dumps(PROFILE, ensure_ascii=False)
    init_script = f"""
      window.__fixtureProfile = {profile_json};
      window.__fixtureResume = {{
        name: "本地测试简历.pdf",
        size: 9,
        type: "application/pdf",
        dataUrl: "data:application/pdf;base64,JVBERi0xLjQK"
      }};
      window.chrome = {{
        runtime: {{
          lastError: null,
          onMessage: {{
            addListener(listener) {{ window.__fixtureMessageListener = listener; }},
            removeListener() {{}}
          }},
          sendMessage(message, callback) {{
            if (message?.type === "OJAF_GET_SETTINGS") {{
              callback({{ ok: true, data: {{ profileV2: window.__fixtureProfile }} }});
              return;
            }}
            callback({{ ok: false, error: "本地验收禁用模型连接" }});
          }}
        }},
        storage: {{
          local: {{
            get(defaults, callback) {{
              callback({{ ...defaults, candidateDefaultResume: window.__fixtureResume }});
            }},
            set(_value, callback) {{ if (callback) callback(); }}
          }},
          onChanged: {{ addListener() {{}} }}
        }}
      }};
    """

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=str(CHROME),
            headless=True,
        )
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_content(FIXTURE.read_text(encoding="utf-8"), wait_until="load")
        page.evaluate(init_script)
        page.add_script_tag(
            content=(EXTENSION / "src" / "content.js").read_text(encoding="utf-8")
        )
        result = page.evaluate(
            """
            () => new Promise((resolve, reject) => {
              const timer = setTimeout(() => reject(new Error("网申填写本地验收超时")), 15000);
              window.__fixtureMessageListener(
                { type: "OJAF_START_AUTOFILL" },
                {},
                (response) => { clearTimeout(timer); resolve(response); }
              );
            })
            """
        )
        debug = page.evaluate(
            """
            () => new Promise((resolve) => {
              window.__fixtureMessageListener(
                { type: "OJAF_GET_DEBUG_SNAPSHOT" },
                {},
                (response) => resolve(response)
              );
            })
            """
        )
        state = page.evaluate(
            """
            () => ({
              nameMatches: document.getElementById("full-name").value === window.__fixtureProfile.sections.basic.values["姓名"],
              emailMatches: document.getElementById("email").value === window.__fixtureProfile.sections.basic.values["邮箱"],
              cityMatches: document.getElementById("city").value === window.__fixtureProfile.sections.basic.values["现居住城市"],
              educationMatches: document.getElementById("education").value === window.__fixtureProfile.sections.basic.values["最高学历"],
              resumeFiles: document.getElementById("resume-upload").files.length,
              identityFiles: document.getElementById("identity-upload").files.length,
              resumeMark: document.getElementById("resume-upload").getAttribute("data-ojaf-mark"),
              identityMark: document.getElementById("identity-upload").getAttribute("data-ojaf-mark"),
              actionClicks: window.__fixtureActionClicks,
              blocked: window.__OJAF_AUTOFILL_BLOCKED__ === true
            })
            """
        )
        browser.close()

    if not result.get("ok") or not result.get("data", {}).get("ok"):
        raise AssertionError(f"autofill failed: {result}")
    expected = {
        "nameMatches": True,
        "emailMatches": True,
        "cityMatches": True,
        "educationMatches": True,
        "resumeFiles": 1,
        "identityFiles": 0,
        "resumeMark": "filled",
        "identityMark": None,
        "actionClicks": 0,
        "blocked": False,
    }
    if state != expected:
        raise AssertionError(
            f"unexpected fixture state: {state}; result: {result}; debug: {debug}"
        )

    print("controlled application extension local browser fixture: ok")


if __name__ == "__main__":
    main()
