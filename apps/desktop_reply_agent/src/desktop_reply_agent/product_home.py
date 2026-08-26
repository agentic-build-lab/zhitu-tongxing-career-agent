from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import math
import tkinter as tk
from tkinter import ttk
from typing import Callable, Iterable


class ProductSurface(StrEnum):
    CONVERSATION = "conversation"
    JOB_SEEKER = "job_seeker"


@dataclass(frozen=True, slots=True)
class ProductSurfaceDefinition:
    surface: ProductSurface
    name: str
    eyebrow: str
    description: str
    promise: str
    tab_titles: tuple[str, ...]


SURFACE_DEFINITIONS = (
    ProductSurfaceDefinition(
        ProductSurface.CONVERSATION,
        "通用对话助手",
        "PERSONAL ASSISTANT",
        "管理桌面消息、联系人、人设、长期记忆和模型设置。",
        "只显示通用对话功能",
        ("消息与审核", "安全总览", "场景、联系人和人设", "识别与模型设置", "知识与长期记忆"),
    ),
    ProductSurfaceDefinition(
        ProductSurface.JOB_SEEKER,
        "求职成长工作台",
        "FOR CANDIDATES",
        "围绕岗位发现、材料、面试、Offer 与学习计划推进求职。",
        "不会出现 HR 招聘页面",
        ("求职中心",),
    ),
)


class ProductSurfaceCatalog:
    def __init__(
        self,
        definitions: Iterable[ProductSurfaceDefinition] = SURFACE_DEFINITIONS,
        *,
        enabled_surfaces: Iterable[ProductSurface | str] | None = None,
    ) -> None:
        resolved_definitions = tuple(definitions)
        if enabled_surfaces is not None:
            enabled = {
                item if isinstance(item, ProductSurface) else ProductSurface(item)
                for item in enabled_surfaces
            }
            resolved_definitions = tuple(
                item for item in resolved_definitions if item.surface in enabled
            )
        self.definitions = resolved_definitions
        self._by_surface = {item.surface: item for item in self.definitions}
        if len(self._by_surface) != len(self.definitions):
            raise ValueError("product surfaces must be unique")

    def get(self, surface: ProductSurface | str) -> ProductSurfaceDefinition:
        try:
            key = surface if isinstance(surface, ProductSurface) else ProductSurface(surface)
        except ValueError as exc:
            raise ValueError(f"unknown product surface: {surface}") from exc
        return self._by_surface[key]

    def visible_tab_titles(self, surface: ProductSurface | str) -> tuple[str, ...]:
        return self.get(surface).tab_titles


@dataclass(frozen=True, slots=True)
class LightFieldFrame:
    curves: tuple[tuple[tuple[float, float], ...], ...]
    particles: tuple[tuple[float, float, float], ...]
    orb_center: tuple[float, float]


class LightFieldMotionModel:
    """Deterministic motion geometry shared by the Canvas and headless tests."""

    @staticmethod
    def frame(width: int, height: int, phase: float) -> LightFieldFrame:
        resolved_width = max(320, int(width))
        resolved_height = max(320, int(height))
        curves = []
        point_count = 34
        for line_index in range(18):
            points = []
            lane = (line_index - 8.5) / 8.5
            for point_index in range(point_count):
                progress = point_index / (point_count - 1)
                x = -35 + progress * (resolved_width + 85)
                envelope = math.sin(progress * math.pi) ** 1.4
                wave = math.sin(
                    progress * math.tau * 1.15
                    + phase
                    + line_index * 0.19
                )
                y = (
                    resolved_height * (0.56 + lane * 0.026)
                    + lane * progress * resolved_height * 0.24
                    + wave * envelope * (16 + line_index * 0.7)
                )
                points.append((x, y))
            curves.append(tuple(points))
        particles = tuple(
            (
                resolved_width * (0.18 + index * 0.125),
                resolved_height
                * (
                    0.50
                    + math.sin(phase * (0.7 + index * 0.04) + index) * 0.14
                ),
                2.3 + (index % 3) * 0.8,
            )
            for index in range(7)
        )
        orb_center = (
            resolved_width * 0.78 + math.sin(phase * 0.45) * 9,
            resolved_height * 0.70 + math.cos(phase * 0.38) * 7,
        )
        return LightFieldFrame(tuple(curves), particles, orb_center)


class AnimatedLightField(tk.Canvas):
    """A native, dependency-free animated light field for the product home."""

    BACKGROUND = "#f8fbff"
    LINE_COLORS = ("#dbe9ff", "#cddfff", "#bdd4ff", "#a9c6ff")

    def __init__(
        self,
        master: tk.Misc,
        *,
        animation_enabled: bool = True,
    ) -> None:
        super().__init__(
            master,
            bg=self.BACKGROUND,
            highlightthickness=0,
            bd=0,
            takefocus=0,
        )
        self.animation_enabled = animation_enabled
        self.phase = 0.0
        self._after_id: str | None = None
        self.bind("<Configure>", self._on_configure)
        self.bind("<Map>", self._on_map)
        self.bind("<Unmap>", self._on_unmap)

    def start(self) -> None:
        if self._after_id is None:
            self._render()

    def stop(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def destroy(self) -> None:
        self.stop()
        super().destroy()

    def _on_configure(self, _event: tk.Event) -> None:
        self._draw_frame()

    def _on_map(self, _event: tk.Event) -> None:
        self.start()

    def _on_unmap(self, _event: tk.Event) -> None:
        self.stop()

    def _render(self) -> None:
        self._after_id = None
        if not self.winfo_exists() or not self.winfo_ismapped():
            return
        self._draw_frame()
        if self.animation_enabled:
            self.phase = (self.phase + 0.045) % math.tau
            self._after_id = self.after(40, self._render)

    def _draw_frame(self) -> None:
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        frame = LightFieldMotionModel.frame(width, height, self.phase)
        self.delete("motion")
        self.create_oval(
            width * 0.42,
            -height * 0.30,
            width * 1.12,
            height * 0.76,
            fill="#f0f6ff",
            outline="",
            tags="motion",
        )
        ox, oy = frame.orb_center
        for radius, color, line_width in (
            (158, "#edf4ff", 1),
            (118, "#dce9ff", 1),
            (76, "#c9dcff", 2),
        ):
            self.create_oval(
                ox - radius,
                oy - radius,
                ox + radius,
                oy + radius,
                outline=color,
                width=line_width,
                tags="motion",
            )
        for index, points in enumerate(frame.curves):
            flattened = [coordinate for point in points for coordinate in point]
            self.create_line(
                *flattened,
                fill=self.LINE_COLORS[index % len(self.LINE_COLORS)],
                width=1 if index % 4 else 2,
                smooth=True,
                splinesteps=8,
                tags="motion",
            )
        for x, y, radius in frame.particles:
            self.create_oval(
                x - radius * 2.3,
                y - radius * 2.3,
                x + radius * 2.3,
                y + radius * 2.3,
                fill="#e5efff",
                outline="",
                tags="motion",
            )
            self.create_oval(
                x - radius,
                y - radius,
                x + radius,
                y + radius,
                fill="#5f9cff",
                outline="",
                tags="motion",
            )


class ProductSelectionHome:
    """A restrained accordion home; no domain repository is touched here."""

    WINDOW_TITLE = "智能工作台"
    BACKGROUND = "#f8fbff"
    PANEL = "#ffffff"
    INK = "#171a20"
    MUTED = "#69717f"
    ACCENT = "#1664ff"
    ACCENT_SOFT = "#edf4ff"
    LINE = "#dbe2ec"

    def __init__(
        self,
        root: tk.Tk,
        *,
        on_select: Callable[[ProductSurface], None],
        catalog: ProductSurfaceCatalog | None = None,
        animation_enabled: bool = True,
    ) -> None:
        self.root = root
        self.on_select = on_select
        self.catalog = catalog or ProductSurfaceCatalog()
        self.animation_enabled = animation_enabled
        self.selected_surface: ProductSurface | None = None
        self.expanded = False
        self._configure_root()
        self.container = tk.Frame(root, bg=self.BACKGROUND)
        self.container.pack(fill=tk.BOTH, expand=True)
        self._build()

    def _configure_root(self) -> None:
        self.root.title(self.WINDOW_TITLE)
        self.root.geometry("1180x760")
        self.root.minsize(940, 640)
        self.root.configure(bg=self.BACKGROUND)
        style = ttk.Style(self.root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Home.TButton", padding=(16, 10), font=("Microsoft YaHei UI", 9))
        style.configure(
            "HomePrimary.TButton",
            padding=(18, 11),
            background=self.ACCENT,
            foreground="#ffffff",
            bordercolor=self.ACCENT,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.map("HomePrimary.TButton", background=[("active", "#0d50d6")])

    def _build(self) -> None:
        sidebar = tk.Frame(self.container, bg="#ffffff", width=188)
        sidebar.pack(side=tk.LEFT, fill=tk.Y)
        sidebar.pack_propagate(False)
        tk.Label(
            sidebar,
            text="智能工作台",
            bg="#ffffff",
            fg=self.INK,
            font=("Microsoft YaHei UI", 14, "bold"),
        ).pack(anchor=tk.W, padx=22, pady=(28, 38))
        for label, active in (("⌂   产品首页", True), ("○   通知", False), ("?   帮助", False), ("⚙   设置", False)):
            tk.Label(
                sidebar,
                text=label,
                bg=self.ACCENT_SOFT if active else "#ffffff",
                fg=self.ACCENT if active else "#424a55",
                anchor=tk.W,
                padx=16,
                pady=12,
                font=("Microsoft YaHei UI", 9, "bold" if active else "normal"),
            ).pack(fill=tk.X, padx=12, pady=2)
        tk.Label(
            sidebar,
            text="◇  数据保存在本机",
            bg="#ffffff",
            fg=self.MUTED,
            font=("Microsoft YaHei UI", 8),
        ).pack(side=tk.BOTTOM, anchor=tk.W, padx=22, pady=24)

        content = tk.Frame(self.container, bg=self.BACKGROUND)
        content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.motion = AnimatedLightField(
            content,
            animation_enabled=self.animation_enabled,
        )
        self.motion.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        intro = tk.Frame(content, bg=self.BACKGROUND, width=500)
        intro.place(relx=0.08, rely=0.13, relwidth=0.52, relheight=0.76)
        tk.Label(
            intro,
            text="开始今天的工作",
            justify=tk.LEFT,
            bg=self.BACKGROUND,
            fg=self.INK,
            font=("Microsoft YaHei UI", 25, "bold"),
        ).pack(anchor=tk.W, pady=(10, 8))
        tk.Label(
            intro,
            text="选择一个工作台，开始处理您的任务。",
            justify=tk.LEFT,
            wraplength=430,
            bg=self.BACKGROUND,
            fg=self.MUTED,
            font=("Microsoft YaHei UI", 10),
        ).pack(anchor=tk.W)
        selector = tk.Frame(
            intro,
            bg=self.PANEL,
            highlightbackground=self.LINE,
            highlightthickness=1,
            padx=18,
            pady=16,
        )
        selector.pack(fill=tk.X, pady=(34, 0))
        tk.Label(
            selector,
            text="选择工作台",
            bg=self.PANEL,
            fg=self.INK,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(anchor=tk.W)

        self.selection_label = tk.StringVar(value="选择一个工作台")
        self.selector_button = tk.Button(
            selector,
            textvariable=self.selection_label,
            command=self.toggle_options,
            anchor=tk.W,
            relief=tk.FLAT,
            bd=0,
            bg="#f8fafc",
            activebackground="#f0f5ff",
            fg=self.INK,
            font=("Microsoft YaHei UI", 10, "bold"),
            padx=15,
            pady=13,
            cursor="hand2",
        )
        self.selector_button.pack(fill=tk.X, pady=(8, 0))
        self.options = tk.Frame(selector, bg=self.PANEL)
        for definition in self.catalog.definitions:
            self._build_option(definition)

        footer = tk.Frame(selector, bg=self.PANEL)
        footer.pack(fill=tk.X, pady=(14, 0))
        self.selection_hint = tk.StringVar(value="请选择工作台后继续")
        tk.Label(
            footer,
            textvariable=self.selection_hint,
            bg=self.PANEL,
            fg=self.MUTED,
            font=("Microsoft YaHei UI", 8),
        ).pack(side=tk.LEFT)
        self.enter_button = ttk.Button(
            footer,
            text="进入",
            style="HomePrimary.TButton",
            command=self.enter,
            state=tk.DISABLED,
        )
        self.enter_button.pack(side=tk.RIGHT)

    def _build_option(self, definition: ProductSurfaceDefinition) -> None:
        card = tk.Frame(
            self.options,
            bg=self.PANEL,
            highlightbackground=self.LINE,
            highlightthickness=1,
            padx=13,
            pady=10,
        )
        card.pack(fill=tk.X, pady=(8, 0))
        text = tk.Frame(card, bg=self.PANEL)
        text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            text,
            text=definition.eyebrow,
            bg=self.PANEL,
            fg=self.ACCENT,
            font=("Microsoft YaHei UI", 7, "bold"),
        ).pack(anchor=tk.W)
        tk.Label(
            text,
            text=definition.name,
            bg=self.PANEL,
            fg=self.INK,
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor=tk.W, pady=(1, 1))
        tk.Label(
            text,
            text=definition.description,
            bg=self.PANEL,
            fg=self.MUTED,
            wraplength=360,
            justify=tk.LEFT,
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor=tk.W)
        tk.Button(
            card,
            text="选择",
            command=lambda surface=definition.surface: self.select(surface),
            relief=tk.FLAT,
            bd=0,
            bg=self.ACCENT_SOFT,
            activebackground="#cce1d9",
            fg=self.ACCENT,
            font=("Microsoft YaHei UI", 8, "bold"),
            padx=13,
            pady=7,
            cursor="hand2",
        ).pack(side=tk.RIGHT, padx=(10, 0))

    def toggle_options(self) -> None:
        self.expanded = not self.expanded
        suffix = "  ▴" if self.expanded else "  ▾"
        base = (
            self.catalog.get(self.selected_surface).name
            if self.selected_surface is not None
            else "选择一个工作台"
        )
        self.selection_label.set(base + suffix)
        if self.expanded:
            self.options.pack(fill=tk.X, after=self.selector_button)
        else:
            self.options.pack_forget()

    def select(self, surface: ProductSurface) -> None:
        definition = self.catalog.get(surface)
        self.selected_surface = surface
        self.expanded = False
        self.options.pack_forget()
        self.selection_label.set(definition.name + "  ▾")
        self.selection_hint.set(definition.promise)
        self.enter_button.configure(state=tk.NORMAL)

    def enter(self) -> None:
        if self.selected_surface is None:
            return
        selected = self.selected_surface
        self.motion.stop()
        self.container.destroy()
        self.on_select(selected)
