$ErrorActionPreference = 'Stop'
$processes = @(Get-CimInstance Win32_Process | ForEach-Object {
    [pscustomobject]@{
        pid = [int]$_.ProcessId
        parent = [int]$_.ParentProcessId
        session = [int]$_.SessionId
        name = $_.Name
        path = $_.ExecutablePath
        started = $_.CreationDate.ToUniversalTime().ToString('o')
    }
})
$signature = Get-AuthenticodeSignature (Join-Path $env:SystemRoot 'System32\dwm.exe')
$helper = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\runtimes\cua_node\ae24355bb21bc6e1\bin\node_modules\@oai\sky\bin\windows\swift\x64\codex-computer-use-swift.exe'
$samples = @(Get-Counter '\GPU Engine(*)\Utilization Percentage' -SampleInterval 1 -MaxSamples 3 |
    ForEach-Object {
        ,@($_.CounterSamples | ForEach-Object {
            if ($_.InstanceName -match '^pid_(\d+)_.*_engtype_(.+)$') {
                [pscustomobject]@{pid=[int]$Matches[1];engine=$Matches[2];value=$_.CookedValue;status=$_.Status}
            }
        })
    })
[pscustomobject]@{
    session = (Get-Process -Id $PID).SessionId
    processes = $processes
    samples = $samples
    dwm_signature = "$($signature.Status)"
    dwm_signer = $signature.SignerCertificate.Subject
    helper_path = $helper
    helper_sha256 = if (Test-Path -LiteralPath $helper) {(Get-FileHash -LiteralPath $helper).Hash}
} | ConvertTo-Json -Depth 6 -Compress
