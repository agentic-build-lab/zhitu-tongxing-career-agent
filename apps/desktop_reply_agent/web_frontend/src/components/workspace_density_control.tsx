import { useEffect, useState } from "react";

export type WorkspaceDensity = "comfortable" | "compact";

export const WORKSPACE_DENSITY_STORAGE_KEY = "candidate_web_density";

function initialWorkspaceDensity(): WorkspaceDensity {
  let density: WorkspaceDensity = "comfortable";
  try {
    const stored = window.localStorage.getItem(WORKSPACE_DENSITY_STORAGE_KEY);
    if (stored === "comfortable" || stored === "compact") density = stored;
  } catch {
    // Browser storage can be unavailable in hardened/private contexts.
  }
  document.documentElement.dataset.density = density;
  return density;
}

export function useWorkspaceDensity() {
  const [density, setDensity] = useState<WorkspaceDensity>(
    initialWorkspaceDensity,
  );

  useEffect(() => {
    document.documentElement.dataset.density = density;
    try {
      window.localStorage.setItem(WORKSPACE_DENSITY_STORAGE_KEY, density);
    } catch {
      // The preference remains active for this tab when storage is blocked.
    }
  }, [density]);

  return [density, setDensity] as const;
}

export function WorkspaceDensityControl({
  density,
  onChange,
}: {
  density: WorkspaceDensity;
  onChange: (density: WorkspaceDensity) => void;
}) {
  return <section
    className="workspace-density-control"
    role="group"
    aria-label="界面显示密度"
  >
    <span>显示密度</span>
    {(["comfortable", "compact"] as WorkspaceDensity[]).map((value) => (
      <button
        key={value}
        type="button"
        aria-pressed={density === value}
        onClick={() => onChange(value)}
      >
        {value === "comfortable" ? "舒适" : "紧凑"}
      </button>
    ))}
  </section>;
}
