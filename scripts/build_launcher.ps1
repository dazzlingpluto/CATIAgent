# Windows PowerShell 5.1. Build the multi-resolution ICO and the GUI launcher.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$assets = Join-Path $root 'desktop\assets'
$icon = Join-Path $assets 'catiagent.ico'
$source = Join-Path $PSScriptRoot 'Launcher.cs'
$exe = Join-Path $root 'CATIAgent.exe'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'The .NET Framework 4.x C# compiler is required to rebuild the launcher.'
}

Add-Type -AssemblyName System.Drawing
$original = [System.Drawing.Bitmap]::FromFile((Join-Path $assets 'catiagent.png'))
$sizes = @(16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
$stream = [System.IO.MemoryStream]::new()
$writer = [System.IO.BinaryWriter]::new($stream)
try {
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]$sizes.Count)
    $offset = 6 + 16 * $sizes.Count
    foreach ($size in $sizes) {
        $frame = [System.Drawing.Bitmap]::new($size, $size)
        $graphics = [System.Drawing.Graphics]::FromImage($frame)
        $encoded = [System.IO.MemoryStream]::new()
        try {
            $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::Half
            $graphics.DrawImage($original, 0, 0, $size, $size)
            $frame.Save($encoded, [System.Drawing.Imaging.ImageFormat]::Png)
            # A dimension of zero in the ICO directory represents 256 pixels.
            $writer.Write([byte]($size % 256))
            $writer.Write([byte]($size % 256))
            $writer.Write([uint16]0)
            $writer.Write([uint16]1)
            $writer.Write([uint16]32)
            $writer.Write([uint32]$encoded.Length)
            $writer.Write([uint32]$offset)
            $nextEntry = $stream.Position
            $stream.Position = $offset
            $writer.Write($encoded.ToArray())
            $offset = $stream.Position
            $stream.Position = $nextEntry
        } finally {
            $graphics.Dispose()
            $frame.Dispose()
            $encoded.Dispose()
        }
    }
    [System.IO.File]::WriteAllBytes($icon, $stream.ToArray())
} finally {
    $writer.Dispose()
    $stream.Dispose()
    $original.Dispose()
}

& $compiler /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll "/win32icon:$icon" "/out:$exe" $source
if ($LASTEXITCODE -ne 0) { throw 'CATIAgent launcher build failed.' }
Write-Host "Built $exe"
