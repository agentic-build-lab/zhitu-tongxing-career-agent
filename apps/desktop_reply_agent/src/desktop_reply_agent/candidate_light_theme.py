from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class CandidateLightPalette:
    CANVAS = "#f4f7fb"
    SURFACE = "#ffffff"
    SURFACE_SUBTLE = "#f7f9fc"
    HERO = "#edf4ff"
    INK = "#182136"
    MUTED = "#6b7890"
    SUBTLE = "#929caf"
    LINE = "#e3e8f1"
    LINE_STRONG = "#d7deea"
    ACCENT = "#246bfd"
    ACCENT_HOVER = "#1559dd"
    ACCENT_SOFT = "#edf3ff"
    VIOLET = "#7457de"
    VIOLET_SOFT = "#f2eeff"
    SUCCESS = "#159b62"
    SUCCESS_SOFT = "#eaf8f1"
    WARNING = "#cc8420"
    WARNING_SOFT = "#fff6e6"
    DANGER = "#cc554d"
    DANGER_SOFT = "#fff0ee"


def configure_candidate_light_theme(
    root: tk.Misc,
    *,
    apply_defaults: bool = False,
) -> None:
    palette = CandidateLightPalette
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    if apply_defaults:
        style.configure(
            "TFrame",
            background=palette.CANVAS,
        )
        style.configure(
            "TLabel",
            background=palette.CANVAS,
            foreground=palette.INK,
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "TLabelframe",
            background=palette.CANVAS,
            bordercolor=palette.LINE,
            relief=tk.SOLID,
            borderwidth=1,
        )
        style.configure(
            "TLabelframe.Label",
            background=palette.CANVAS,
            foreground=palette.INK,
            font=("Microsoft YaHei UI", 9, "bold"),
        )
        style.configure(
            "TButton",
            background=palette.SURFACE,
            foreground="#354158",
            bordercolor=palette.LINE_STRONG,
            padding=(11, 7),
            font=("Microsoft YaHei UI", 9),
        )
        style.map(
            "TButton",
            background=[
                ("active", palette.ACCENT_SOFT),
                ("disabled", "#eef1f5"),
            ],
            foreground=[("active", palette.ACCENT), ("disabled", palette.SUBTLE)],
            bordercolor=[("active", "#c9d7f2")],
        )
        style.configure(
            "TEntry",
            fieldbackground=palette.SURFACE,
            foreground=palette.INK,
            bordercolor=palette.LINE_STRONG,
            padding=6,
        )
        style.configure(
            "TCombobox",
            fieldbackground=palette.SURFACE,
            background=palette.SURFACE,
            foreground=palette.INK,
            bordercolor=palette.LINE_STRONG,
            padding=6,
        )
        style.configure(
            "TCheckbutton",
            background=palette.CANVAS,
            foreground=palette.INK,
        )
        style.configure(
            "TRadiobutton",
            background=palette.CANVAS,
            foreground=palette.INK,
        )
        style.configure(
            "TPanedwindow",
            background=palette.CANVAS,
        )
        style.configure(
            "Treeview",
            background=palette.SURFACE,
            fieldbackground=palette.SURFACE,
            foreground=palette.INK,
            bordercolor=palette.LINE,
            rowheight=32,
            font=("Microsoft YaHei UI", 9),
        )
        style.configure(
            "Treeview.Heading",
            background=palette.SURFACE_SUBTLE,
            foreground=palette.MUTED,
            bordercolor=palette.LINE,
            font=("Microsoft YaHei UI", 8, "bold"),
            padding=(7, 7),
        )
        style.map(
            "Treeview",
            background=[("selected", palette.ACCENT_SOFT)],
            foreground=[("selected", palette.INK)],
        )
        style.configure(
            "TNotebook",
            background=palette.CANVAS,
            borderwidth=0,
        )
        style.configure(
            "TNotebook.Tab",
            background="#edf1f7",
            foreground=palette.MUTED,
            padding=(15, 9),
            font=("Microsoft YaHei UI", 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[
                ("selected", palette.SURFACE),
                ("active", "#f7f9fd"),
            ],
            foreground=[("selected", palette.ACCENT)],
        )

    style.configure(
        "Candidate.Root.TFrame",
        background=palette.CANVAS,
    )
    style.configure(
        "Candidate.Surface.TFrame",
        background=palette.SURFACE,
        bordercolor=palette.LINE,
        relief=tk.SOLID,
        borderwidth=1,
    )
    style.configure(
        "Candidate.PageTitle.TLabel",
        background=palette.CANVAS,
        foreground=palette.INK,
        font=("Microsoft YaHei UI", 20, "bold"),
    )
    style.configure(
        "Candidate.PageSubtitle.TLabel",
        background=palette.CANVAS,
        foreground=palette.MUTED,
        font=("Microsoft YaHei UI", 9),
    )
    style.configure(
        "Candidate.Status.TLabel",
        background=palette.ACCENT_SOFT,
        foreground=palette.ACCENT,
        padding=(10, 5),
        font=("Microsoft YaHei UI", 8, "bold"),
    )
    style.configure(
        "Candidate.Primary.TButton",
        background=palette.ACCENT,
        foreground="#ffffff",
        bordercolor=palette.ACCENT,
        padding=(15, 9),
        font=("Microsoft YaHei UI", 9, "bold"),
    )
    style.map(
        "Candidate.Primary.TButton",
        background=[
            ("active", palette.ACCENT_HOVER),
            ("disabled", "#aebce5"),
        ],
        foreground=[("disabled", "#f3f5fb")],
    )
    style.configure(
        "Candidate.Secondary.TButton",
        background=palette.SURFACE,
        foreground=palette.INK,
        bordercolor=palette.LINE_STRONG,
        padding=(13, 8),
        font=("Microsoft YaHei UI", 9),
    )
    style.map(
        "Candidate.Secondary.TButton",
        background=[("active", palette.SURFACE_SUBTLE)],
        bordercolor=[("active", "#c8d3e5")],
    )
    style.configure(
        "Candidate.TNotebook",
        background=palette.CANVAS,
        borderwidth=0,
    )
    style.configure(
        "Candidate.TNotebook.Tab",
        background="#edf1f7",
        foreground=palette.MUTED,
        padding=(14, 9),
        font=("Microsoft YaHei UI", 9),
    )
    style.map(
        "Candidate.TNotebook.Tab",
        background=[
            ("selected", palette.SURFACE),
            ("active", "#f7f9fd"),
        ],
        foreground=[("selected", palette.ACCENT)],
    )
    style.configure(
        "CandidateShell.TNotebook",
        background=palette.CANVAS,
        borderwidth=0,
        tabmargins=(0, 0, 0, 0),
    )
    style.layout("CandidateShell.TNotebook.Tab", [])
    style.configure(
        "CandidateWorkspace.TNotebook",
        background=palette.CANVAS,
        borderwidth=0,
        tabmargins=(0, 0, 0, 0),
    )
    style.layout("CandidateWorkspace.TNotebook.Tab", [])
    style.configure(
        "Candidate.Horizontal.TProgressbar",
        troughcolor="#edf1f7",
        background=palette.ACCENT,
        bordercolor="#edf1f7",
        lightcolor=palette.ACCENT,
        darkcolor=palette.ACCENT,
        thickness=7,
    )
