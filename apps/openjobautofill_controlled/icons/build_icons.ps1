[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

function New-RoundedRectanglePath {
    param(
        [float]$X,
        [float]$Y,
        [float]$Width,
        [float]$Height,
        [float]$Radius
    )
    $diameter = $Radius * 2
    $path = [System.Drawing.Drawing2D.GraphicsPath]::new()
    $path.AddArc($X, $Y, $diameter, $diameter, 180, 90)
    $path.AddArc($X + $Width - $diameter, $Y, $diameter, $diameter, 270, 90)
    $path.AddArc($X + $Width - $diameter, $Y + $Height - $diameter, $diameter, $diameter, 0, 90)
    $path.AddArc($X, $Y + $Height - $diameter, $diameter, $diameter, 90, 90)
    $path.CloseFigure()
    return $path
}

$canvasSize = 512
$canvas = [System.Drawing.Bitmap]::new($canvasSize, $canvasSize, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$graphics = [System.Drawing.Graphics]::FromImage($canvas)
$graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$graphics.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
$graphics.Clear([System.Drawing.Color]::Transparent)

$outer = New-RoundedRectanglePath -X 24 -Y 24 -Width 464 -Height 464 -Radius 112
$outerRect = [System.Drawing.RectangleF]::new(24, 24, 464, 464)
$background = [System.Drawing.Drawing2D.LinearGradientBrush]::new(
    $outerRect,
    [System.Drawing.ColorTranslator]::FromHtml("#4d7be2"),
    [System.Drawing.ColorTranslator]::FromHtml("#254fae"),
    45
)
$graphics.FillPath($background, $outer)

$inner = New-RoundedRectanglePath -X 62 -Y 62 -Width 388 -Height 388 -Radius 88
$innerPen = [System.Drawing.Pen]::new([System.Drawing.Color]::FromArgb(42, 255, 255, 255), 10)
$graphics.DrawPath($innerPen, $inner)

$font = [System.Drawing.Font]::new("Microsoft YaHei UI", 252, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$format = [System.Drawing.StringFormat]::new()
$format.Alignment = [System.Drawing.StringAlignment]::Center
$format.LineAlignment = [System.Drawing.StringAlignment]::Center
$textRect = [System.Drawing.RectangleF]::new(0, 54, 512, 390)
$graphics.DrawString("申", $font, [System.Drawing.Brushes]::White, $textRect, $format)

foreach ($size in @(16, 32, 48, 128)) {
    $output = [System.Drawing.Bitmap]::new($size, $size, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $outputGraphics = [System.Drawing.Graphics]::FromImage($output)
    $outputGraphics.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
    $outputGraphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $outputGraphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $outputGraphics.DrawImage($canvas, 0, 0, $size, $size)
    $target = Join-Path $PSScriptRoot "icon$size.png"
    $output.Save($target, [System.Drawing.Imaging.ImageFormat]::Png)
    $outputGraphics.Dispose()
    $output.Dispose()
}

$format.Dispose()
$font.Dispose()
$innerPen.Dispose()
$inner.Dispose()
$background.Dispose()
$outer.Dispose()
$graphics.Dispose()
$canvas.Dispose()
