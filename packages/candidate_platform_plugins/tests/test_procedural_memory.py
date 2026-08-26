from __future__ import annotations

from candidate_platform_plugins import PlatformProceduralMemoryStore


def test_memory_reuses_boss_experience_and_reinforces_duplicates(tmp_path) -> None:
    store = PlatformProceduralMemoryStore(tmp_path / "platform_memory.sqlite3")
    values = {
        "content": "上传简历后先确认文件名再进入预览",
        "job_url": "https://www.zhipin.com/job_detail/one.html",
        "category": "form_strategy",
        "success": True,
        "plugin_name": "boss_jobs_candidate",
        "plugin_version": "1.0.0",
    }

    first = store.add(**values)
    second = store.add(**values)
    memories = store.for_job(
        "https://m.zhipin.com/job_detail/two.html",
        limit=10,
    )

    assert first["created"] is True
    assert second["created"] is False
    assert len(memories) == 1
    assert memories[0]["platform_id"] == "boss_jobs"
    assert float(memories[0]["confidence"]) > float(first["confidence"])


def test_failure_recovery_memory_is_injected_into_future_runs(tmp_path) -> None:
    store = PlatformProceduralMemoryStore(tmp_path / "platform_memory.sqlite3")
    store.add(
        content="这个按钮文字相似但不是发送按钮",
        job_url="https://www.zhipin.com/job_detail/one.html",
        category="failure_recovery",
        success=False,
        plugin_name="boss_jobs_candidate",
        plugin_version="1.0.0",
    )

    memories = store.for_job("https://www.zhipin.com/job_detail/two.html")

    assert len(memories) == 1
    assert memories[0]["category"] == "failure_recovery"
    assert memories[0]["success"] == 0
