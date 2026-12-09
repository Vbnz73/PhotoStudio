$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms

$repoRoot = $PSScriptRoot
Set-Location -LiteralPath $repoRoot
$resultDir = Join-Path $repoRoot 'Результаты_Stage2A'
New-Item -ItemType Directory -Path $resultDir -Force | Out-Null
$runLog = Join-Path $resultDir 'Запуск.log'
$startupLog = Join-Path $resultDir 'Проверка_запуска.txt'
$benchmark = Join-Path $repoRoot 'benchmarks\warp_latency_windows.py'

function Show-Message([string]$text, [string]$title, [System.Windows.Forms.MessageBoxIcon]$icon) {
    [void][System.Windows.Forms.MessageBox]::Show(
        $text, $title,
        [System.Windows.Forms.MessageBoxButtons]::OK,
        $icon
    )
}

function Add-Candidate([string]$exe, [string[]]$prefix, [string]$label) {
    if ([string]::IsNullOrWhiteSpace($exe)) { return }
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { return }
    $key = $exe.ToLowerInvariant() + ' ' + ($prefix -join ' ')
    if ($script:seenCandidates.ContainsKey($key)) { return }
    $script:seenCandidates[$key] = $true
    $script:pythonCandidates.Add(@{ Exe = $exe; Prefix = $prefix; Label = $label })
}

function Invoke-Python([hashtable]$candidate, [string[]]$arguments) {
    $allArgs = @()
    if ($candidate.Prefix) { $allArgs += $candidate.Prefix }
    $allArgs += $arguments
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $candidate.Exe @allArgs 2>&1
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
    }
    return @{ Output = @($output | ForEach-Object { [string]$_ }); ExitCode = $exitCode }
}

try {
    if (-not (Test-Path -LiteralPath $benchmark -PathType Leaf)) {
        throw "Не найден файл бенчмарка:`n$benchmark`n`nПроверьте, что архив Stage 2A распакован целиком."
    }

    # Не меняем системные переменные: это действует только внутри лаунчера.
    $env:QT_QPA_PLATFORM = 'windows'
    $env:MPLBACKEND = 'Agg'

    $script:pythonCandidates = New-Object 'System.Collections.Generic.List[object]'
    $script:seenCandidates = @{}

    foreach ($relative in @('.venv\Scripts\python.exe', 'venv\Scripts\python.exe')) {
        Add-Candidate (Join-Path $repoRoot $relative) @() $relative
    }

    # Дополнительное готовое окружение можно указать явно.
    if ($env:PHOTOSTUDIO_PYTHON) {
        Add-Candidate $env:PHOTOSTUDIO_PYTHON @() 'PHOTOSTUDIO_PYTHON'
    }

    # Ищем существующие экспериментальные checkout PhotoStudio без привязки
    # к конкретному имени папки или номеру Stage 1.
    $experimentsRoot = 'Z:\PhotoStudio\02_Эксперименты'
    if (Test-Path -LiteralPath $experimentsRoot -PathType Container) {
        Get-ChildItem -LiteralPath $experimentsRoot -Directory -Filter 'PhotoStudio-stage1-*' |
            Sort-Object LastWriteTime -Descending |
            ForEach-Object {
                Add-Candidate (Join-Path $_.FullName '.venv\Scripts\python.exe') @() 'окружение PhotoStudio из экспериментального checkout'
            }
    }

    $pyCommand = Get-Command 'py.exe' -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandType -eq 'Application' } |
        Select-Object -First 1
    if ($pyCommand) {
        foreach ($version in @('-3.12', '-3.13', '-3.11', '-3.10', '-3')) {
            Add-Candidate $pyCommand.Source @($version) "py $version"
        }
    }

    $pythonCommand = Get-Command 'python.exe' -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandType -eq 'Application' } |
        Select-Object -First 1
    if ($pythonCommand -and $pythonCommand.Source -notmatch '\\WindowsApps\\') {
        Add-Candidate $pythonCommand.Source @() 'python.exe из PATH'
    }

    $userPythonRoot = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    if (Test-Path -LiteralPath $userPythonRoot -PathType Container) {
        Get-ChildItem -LiteralPath $userPythonRoot -Directory -Filter 'Python*' |
            Sort-Object Name -Descending |
            ForEach-Object {
                Add-Candidate (Join-Path $_.FullName 'python.exe') @() $_.Name
            }
    }

    $probe = @'
import importlib.util, json, os, sys
root = os.getcwd()
sys.path[:0] = [root, os.path.join(root, 'tests'), os.path.join(root, 'build_tools')]
if sys.platform != 'win32':
    raise RuntimeError('Запуск возможен только в Windows.')
import numpy
import PySide6
from PySide6.QtTest import QTest
import cv2
try:
    from ai_edge_litert.interpreter import Interpreter
except ImportError:
    from tflite_runtime.interpreter import Interpreter
import face_landmarker_lite
import test_photo_export_ui
if test_photo_export_ui.DEPENDENCY_ERROR:
    raise RuntimeError(test_photo_export_ui.DEPENDENCY_ERROR)
print(json.dumps({'python': sys.version.split()[0], 'numpy': numpy.__version__, 'pyside6': PySide6.__version__}))
'@

    $selectedPython = $null
    $probeFailures = New-Object 'System.Collections.Generic.List[string]'
    foreach ($candidate in $pythonCandidates) {
        $check = Invoke-Python $candidate @('-c', $probe)
        if ($check.ExitCode -eq 0) {
            $selectedPython = $candidate
            $pythonInfo = ($check.Output | Select-Object -Last 1)
            break
        }
        $detail = ($check.Output | Select-Object -Last 3) -join ' '
        $probeFailures.Add("$($candidate.Label): $detail")
    }

    if (-not $selectedPython) {
        $details = if ($probeFailures.Count -gt 0) {
            ($probeFailures -join "`r`n")
        } else {
            'В системе не обнаружены Python Launcher или python.exe.'
        }
        @"
Проверка Python и зависимостей Stage 2A не пройдена.
Требуются Python с установленными зависимостями PhotoStudio (PySide6, NumPy, OpenCV, ai-edge-litert) и файлы проекта.
Ничего не устанавливалось, системные настройки не менялись.

Найденные варианты:
$details
"@ | Set-Content -LiteralPath $startupLog -Encoding UTF8
        Show-Message (
            "Не удалось найти совместимый Python с нужными компонентами PhotoStudio.`n`n" +
            "Ничего не устанавливалось. Передайте специалисту файл:`n$startupLog"
        ) 'Stage 2A — требуется подготовленная среда' ([System.Windows.Forms.MessageBoxIcon]::Warning)
        exit 2
    }

    function Select-Photo([string]$title) {
        $dialog = New-Object System.Windows.Forms.OpenFileDialog
        $dialog.Title = $title
        $dialog.Filter = 'Фотографии (*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff)|*.jpg;*.jpeg;*.png;*.bmp;*.tif;*.tiff|Все файлы (*.*)|*.*'
        $dialog.CheckFileExists = $true
        $dialog.Multiselect = $false
        $dialog.InitialDirectory = [Environment]::GetFolderPath('MyPictures')
        $choice = $dialog.ShowDialog()
        if ($choice -ne [System.Windows.Forms.DialogResult]::OK) { return $null }
        return $dialog.FileName
    }

    $largeImage = Select-Photo 'Выберите БОЛЬШУЮ фотографию (желательно от 10 Мп)'
    if (-not $largeImage) {
        Show-Message 'Выбор отменён. Бенчмарк не запускался.' 'Stage 2A' ([System.Windows.Forms.MessageBoxIcon]::Information)
        exit 0
    }
    $smallImage = Select-Photo 'Выберите МАЛЕНЬКУЮ фотографию (например 1–3 Мп)'
    if (-not $smallImage) {
        Show-Message 'Выбор отменён. Бенчмарк не запускался.' 'Stage 2A' ([System.Windows.Forms.MessageBoxIcon]::Information)
        exit 0
    }
    if ([IO.Path]::GetFullPath($largeImage) -eq [IO.Path]::GetFullPath($smallImage)) {
        Show-Message 'Нужно выбрать два разных файла. Запустите лаунчер ещё раз.' 'Stage 2A' ([System.Windows.Forms.MessageBoxIcon]::Warning)
        exit 2
    }

    $sizeCheck = @'
import sys
from PySide6.QtGui import QImageReader
paths = sys.argv[1:]
def dimensions(path):
    reader = QImageReader(path)
    reader.setAutoTransform(False)
    size = reader.size()
    if not size.isValid():
        raise RuntimeError(f'Не удалось прочитать изображение: {path}: {reader.errorString()}')
    return size.width(), size.height()
large = dimensions(paths[0])
small = dimensions(paths[1])
if min(large) < 640 or min(small) < 640:
    raise RuntimeError(f'Обе фотографии должны быть не меньше 640×640 по короткой стороне: large={large}, small={small}.')
if large[0] * large[1] <= small[0] * small[1]:
    raise RuntimeError(f'Первая фотография должна быть больше второй по числу пикселей: large={large}, small={small}.')
print(f'Large: {large[0]}x{large[1]} ({large[0]*large[1]/1_000_000:.1f} MP); small: {small[0]}x{small[1]} ({small[0]*small[1]/1_000_000:.1f} MP)')
'@
    $imageCheck = Invoke-Python $selectedPython @('-c', $sizeCheck, $largeImage, $smallImage)
    if ($imageCheck.ExitCode -ne 0) {
        $reason = $imageCheck.Output -join "`r`n"
        Show-Message ("Проверка фотографий не пройдена:`n`n$reason`n`nНичего не запускалось.") 'Stage 2A — проверьте фотографии' ([System.Windows.Forms.MessageBoxIcon]::Warning)
        exit 2
    }

    $readyText = @"
Фотографии проверены:
$($imageCheck.Output -join "`r`n")

Сейчас запустятся короткие и длинные тестовые мазки. Окно PhotoStudio будет открываться автоматически. Не закрывайте окна и не работайте за компьютером, пока проверка не завершится.

После теста JSON и Markdown-отчёт появятся в:
$resultDir

Нажмите OK, чтобы начать.
"@
    $answer = [System.Windows.Forms.MessageBox]::Show(
        $readyText, 'Stage 2A — готово к запуску',
        [System.Windows.Forms.MessageBoxButtons]::OKCancel,
        [System.Windows.Forms.MessageBoxIcon]::Information
    )
    if ($answer -ne [System.Windows.Forms.DialogResult]::OK) {
        Show-Message 'Запуск отменён. Замеры не проводились.' 'Stage 2A' ([System.Windows.Forms.MessageBoxIcon]::Information)
        exit 0
    }

    $jsonReport = Join-Path $resultDir 'warp-stage2a.json'
    $markdownReport = Join-Path $resultDir 'warp-stage2a.md'
    $runArgs = @()
    if ($selectedPython.Prefix) { $runArgs += $selectedPython.Prefix }
    $runArgs += @(
        $benchmark,
        '--large-image', $largeImage,
        '--small-image', $smallImage,
        '--output', $jsonReport,
        '--repeats', '3'
    )

    "Interpreter: $($selectedPython.Label)`r`nPython details: $pythonInfo`r`nLarge image: $largeImage`r`nSmall image: $smallImage`r`nStarted: $(Get-Date -Format o)" |
        Set-Content -LiteralPath $runLog -Encoding UTF8
    Write-Host 'Stage 2A выполняется. Не закрывайте это окно.'
    Write-Host "Лог запуска: $runLog"
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $selectedPython.Exe @runArgs 2>&1 | Tee-Object -FilePath $runLog -Append
        $runExitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previousErrorAction
    }

    if ($runExitCode -ne 0 -or
        -not (Test-Path -LiteralPath $jsonReport -PathType Leaf) -or
        -not (Test-Path -LiteralPath $markdownReport -PathType Leaf)) {
        Show-Message (
            "Бенчмарк завершился с ошибкой или не создал оба отчёта.`n`n" +
            "Подробности сохранены в:`n$runLog`n`n" +
            "Ничего не устанавливалось. Передайте специалисту файлы из:`n$resultDir"
        ) 'Stage 2A — ошибка запуска' ([System.Windows.Forms.MessageBoxIcon]::Error)
        exit 1
    }

    Start-Process -FilePath 'explorer.exe' -ArgumentList @("`"$resultDir`"")
    Show-Message (
        "Проверка завершена.`n`nJSON:`n$jsonReport`n`nMarkdown-отчёт:`n$markdownReport`n`nПапка с файлами открыта в Проводнике."
    ) 'Stage 2A — готово' ([System.Windows.Forms.MessageBoxIcon]::Information)
    exit 0
}
catch {
    $message = $_.Exception.Message
    try {
        @"
Ошибка лаунчера: $message
Время: $(Get-Date -Format o)
"@ | Add-Content -LiteralPath $startupLog -Encoding UTF8
    } catch {}
    Show-Message (
        "Не удалось запустить Stage 2A.`n`n$message`n`nЕсли появилась папка Результаты_Stage2A, передайте специалисту файл проверки запуска или лог. Ничего не устанавливалось."
    ) 'Stage 2A — ошибка' ([System.Windows.Forms.MessageBoxIcon]::Error)
    exit 1
}
