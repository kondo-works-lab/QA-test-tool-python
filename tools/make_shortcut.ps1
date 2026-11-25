<#
QA試験 Python版のショートカットをデスクトップに作る。

使い方（このフォルダの一つ上 = qa-test-tool-python で実行）：
    powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1
名前を変えるとき：
    powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1 -Name "検査表"

pythonw.exe で起動するので、黒い画面（コンソール）は出ない。
先に .venv を作っておくこと（README の「セットアップと起動」）。
#>
param(
    [string]$Name = "QA試験"
)

$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$script = Join-Path $root "qa_test.py"
$icon = Join-Path $root "app\icon.ico"

if (-not (Test-Path $pythonw)) {
    Write-Error ".venv が見つかりません。README の手順で先に作ってください：$pythonw"
    exit 1
}

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "$Name.lnk"

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $pythonw
$lnk.Arguments = "`"$script`""
$lnk.WorkingDirectory = $root
$lnk.IconLocation = "$icon,0"
$lnk.Description = "QA試験 Python版（検査表ツール）"
$lnk.Save()

Write-Output "ショートカットを作りました：$lnkPath"