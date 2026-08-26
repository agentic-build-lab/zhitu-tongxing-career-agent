from __future__ import annotations

import argparse
from pathlib import Path

from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas


def build(output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    width, height = landscape(A4)
    pdf = canvas.Canvas(str(output), pagesize=(width, height))
    pdf.setTitle("Synthetic Pump Shaft Drawing V1")
    pdf.setAuthor("Codex-assisted synthetic fixture")
    pdf.setLineWidth(1)
    pdf.rect(24, 24, width - 48, height - 48)
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(42, height - 55, "SYNTHETIC TRAINING DRAWING - NOT FOR MANUFACTURING")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(42, height - 74, "Self-authored fixture. No customer or enterprise drawing data.")

    center_y = height / 2 + 20
    pdf.setLineWidth(2)
    pdf.rect(130, center_y - 35, 430, 70)
    pdf.line(210, center_y - 35, 210, center_y + 35)
    pdf.line(480, center_y - 35, 480, center_y + 35)
    pdf.setLineWidth(0.6)
    pdf.line(130, center_y + 65, 560, center_y + 65)
    pdf.line(130, center_y + 60, 130, center_y + 70)
    pdf.line(560, center_y + 60, 560, center_y + 70)
    pdf.setFont("Helvetica", 9)
    pdf.drawCentredString(345, center_y + 72, "120.00 +/- 0.10 mm")
    pdf.drawString(290, center_y - 58, "SHAFT DIAMETER 25.00 +/- 0.02 mm")
    pdf.drawString(292, center_y + 8, "KEYWAY 8 x 4")
    pdf.drawString(292, center_y - 8, "SURFACE FINISH Ra1.6")

    table_x, table_y = 520, 42
    table_w, table_h = 280, 120
    pdf.rect(table_x, table_y, table_w, table_h)
    for offset in (25, 50, 75, 100):
        pdf.line(table_x, table_y + offset, table_x + table_w, table_y + offset)
    pdf.setFont("Helvetica-Bold", 8)
    pdf.drawString(table_x + 8, table_y + 105, "TITLE BLOCK / MACHINE TAGS")
    pdf.setFont("Helvetica", 8)
    tags = [
        "DRAWING_ID=PUMP-SHAFT-001",
        "REVISION=A",
        "MATERIAL=42CrMo",
        "DIMENSION|shaft_diameter|25.00|0.02",
        "DIMENSION|overall_length|120.00|0.10",
        "FEATURE|keyway|8x4",
        "FEATURE|surface_finish|Ra1.6",
    ]
    for index, tag in enumerate(tags):
        pdf.drawString(table_x + 8, table_y + 90 - index * 12, tag)
    pdf.setFont("Helvetica", 7)
    pdf.drawRightString(width - 42, 31, "SYNTHETIC-PDF-V1 | Page 1 of 1")
    pdf.save()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="../../output/pdf/synthetic_pump_shaft_drawing_v1.pdf")
    args = parser.parse_args()
    build(Path(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

