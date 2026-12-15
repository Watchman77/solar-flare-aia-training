$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitProcess -or $PSVersionTable.PSEdition -ne 'Desktop' -or $PSVersionTable.PSVersion.Major -ne 5) { throw 'Unexpected PowerShell interpreter' }
$modules = [ordered]@{
  'Microsoft.PowerShell.Security' = @('Get-AuthenticodeSignature')
  'Microsoft.PowerShell.Utility' = @('Get-FileHash', 'ConvertTo-Json')
  'Microsoft.PowerShell.Management' = @('Join-Path', 'Test-Path', 'Get-Process')
  'CimCmdlets' = @('Get-CimInstance')
  'Microsoft.PowerShell.Diagnostics' = @('Get-Counter')
}
$origins = [ordered]@{}
foreach ($module in $modules.Keys) {
  $folder = [IO.Path]::Combine($PSHOME, 'Modules', $module)
  $manifest = [IO.Path]::Combine($folder, $module + '.psd1')
  if (-not [IO.File]::Exists($manifest)) { throw "Installed manifest absent: $manifest" }
  $loaded = @(Import-Module -Name $manifest -PassThru -ErrorAction Stop)
  $expectedPath = $manifest
  if ($module -eq 'CimCmdlets') {
    $expectedPath = [IO.Path]::Combine($env:SystemRoot, 'Microsoft.Net\assembly\GAC_MSIL\Microsoft.Management.Infrastructure.CimCmdlets\v4.0_1.0.0.0__31bf3856ad364e35\Microsoft.Management.Infrastructure.CimCmdlets.dll')
  }
  if ($loaded.Count -ne 1 -or $loaded[0].Name -ne $module -or $loaded[0].Path -ne $expectedPath) { throw "Unexpected module origin: $module ($($loaded.ModuleBase))" }
  foreach ($name in $modules[$module]) {
    $cmd = @(Get-Command -Name $name -ListImported -ErrorAction Stop)
    $expectedType = if ($name -eq 'Get-FileHash') { 'Function' } else { 'Cmdlet' }
    if ($cmd.Count -ne 1 -or $cmd[0].CommandType -ne $expectedType -or $cmd[0].Source -ne $module -or $cmd[0].Module.Path -ne $expectedPath) { throw "Unexpected command origin: $name ($($cmd.Source), $($cmd.Module.ModuleBase))" }
    $origins[$name] = @{ source=$cmd[0].Source; base=$cmd[0].Module.ModuleBase; manifest=$manifest; actual_path=$cmd[0].Module.Path; command_type=[string]$cmd[0].CommandType }
  }
}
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
$helper = Join-Path $env:LOCALAPPDATA 'OpenAI\Codex\runtimes\cua_node\0ee090206302a6d4\bin\node_modules\@oai\sky\bin\windows\swift\x64\codex-computer-use-swift.exe'
$helperParent = 'C:\Program Files\WindowsApps\OpenAI.Codex_26.1209.5187.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe'
$helperSignature = if (Test-Path -LiteralPath $helper) { Get-AuthenticodeSignature -LiteralPath $helper }
$parentSignature = if (Test-Path -LiteralPath $helperParent) { Get-AuthenticodeSignature -LiteralPath $helperParent }
$parentHash = $null
if (Test-Path -LiteralPath $helperParent) { $parentHash = (Get-FileHash -LiteralPath $helperParent).Hash }
$helperHash = $null
if (Test-Path -LiteralPath $helper) { $helperHash = (Get-FileHash -LiteralPath $helper).Hash }
$samples = @(Get-Counter '\GPU Engine(*)\Utilization Percentage' -SampleInterval 1 -MaxSamples 3 |
    ForEach-Object {
        ,@($_.CounterSamples | ForEach-Object {
            if ($_.InstanceName -match '^pid_(\d+)_.*_engtype_(.+)$') {
                [pscustomobject]@{pid=[int]$Matches[1];engine=$Matches[2];value=$_.CookedValue;status=$_.Status}
            }
        })
    })
[pscustomobject]@{
    command_origins = $origins
    session = (Get-Process -Id $PID).SessionId
    processes = $processes
    samples = $samples
    dwm_signature = "$($signature.Status)"
    dwm_signer = $signature.SignerCertificate.Subject
    helper_path = $helper
    helper_signature = "$($helperSignature.Status)"
    helper_thumbprint = $helperSignature.SignerCertificate.Thumbprint
    parent_signature = "$($parentSignature.Status)"
    parent_thumbprint = $parentSignature.SignerCertificate.Thumbprint
    parent_sha256 = $parentHash
    helper_sha256 = $helperHash
} | ConvertTo-Json -Depth 6 -Compress
