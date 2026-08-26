from __future__ import annotations

import pytest

from candidate_platform_plugins import (
    BrowserProfileInUse,
    PROFILE_LEASE_FILE_NAME,
    reserve_browser_profile,
)


def test_browser_profile_lease_is_exclusive_and_reusable(tmp_path) -> None:
    profile_directory = tmp_path / "boss_jobs"

    with reserve_browser_profile(profile_directory, owner="first"):
        assert (profile_directory / PROFILE_LEASE_FILE_NAME).is_file()
        with pytest.raises(BrowserProfileInUse):
            with reserve_browser_profile(profile_directory, owner="second"):
                pass

    with reserve_browser_profile(profile_directory, owner="third"):
        pass


def test_browser_profile_lease_requires_an_owner(tmp_path) -> None:
    with pytest.raises(ValueError, match="所有者不能为空"):
        with reserve_browser_profile(tmp_path / "boss_jobs", owner="  "):
            pass
