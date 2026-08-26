from __future__ import annotations

from typing import Protocol


class ScenarioExternalActionView(Protocol):
    external_action_domain: str


class ScenarioCollectionView(Protocol):
    scenarios: dict[str, ScenarioExternalActionView]


def is_recruitment_external_action(
    scenario_id: str,
    profiles: ScenarioCollectionView | None = None,
) -> bool:
    """Fail closed for every recruitment scenario, including future plug-ins."""

    normalized_id = scenario_id.strip().casefold()
    if profiles is not None:
        scenario = profiles.scenarios.get(scenario_id)
        if scenario is not None:
            domain = str(scenario.external_action_domain).strip().casefold()
            if domain == "recruitment":
                return True
    return normalized_id == "recruitment" or normalized_id.startswith(
        "recruitment_"
    )

