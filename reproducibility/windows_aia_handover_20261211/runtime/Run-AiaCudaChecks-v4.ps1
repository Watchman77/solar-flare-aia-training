$diagnostic = Join-Path $env:USERPROFILE 'Downloads\AIA_Diagnostic_20261019\AIA_Diagnostic'
$python = Join-Path $diagnostic '.venv\Scripts\python.exe'
$runs = Join-Path $PSScriptRoot 'aia_preprocessing_runs'
$launcher = Join-Path $runs 'launch_validation.py'
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
$probe = Join-Path $runs "gpu_v4_precheck_$stamp"
New-Item -ItemType Directory -Path $probe -ErrorAction Stop | Out-Null

$check = @'
import pathlib, sys
sys.path[:0] = sys.argv[1:3]
import run_diagnostic as ref
import windows_gpu_guard_v4 as guard
guard.inspect(ref.smi, pathlib.Path(sys.argv[3]), ref.dump)
'@
& $python -B -c $check $diagnostic $runs $probe 2>&1 |
    Tee-Object -FilePath (Join-Path $probe 'console.txt')
$code = $LASTEXITCODE
@{ exit = $code; scope = 'Read-only WDDM GPU guard v4 precheck' } |
    ConvertTo-Json | Set-Content -LiteralPath (Join-Path $probe 'actual_exit.json')
Write-Host "GPU guard receipt: $probe"
if ($code -ne 0) { return }

foreach ($count in @(8, 66)) {
    $runName = "candidate${count}_v4_$stamp"
    & $python -B $launcher $diagnostic $runName $count v4
    $code = $LASTEXITCODE
    Write-Host "Exit $code. Receipt: $(Join-Path $runs $runName)"
    if ($code -ne 0) { return }
}
