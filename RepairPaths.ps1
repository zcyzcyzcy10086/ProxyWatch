param([switch]$Apply,[switch]$Watch,[guid]$Id,[string]$Expected,[switch]$Audit,[switch]$Library)
$ErrorActionPreference='Stop'
if($PSVersionTable.PSEdition -eq 'Desktop'){
 foreach($module in @('Microsoft.PowerShell.Security','NetSecurity')){
    $modulePath=Join-Path $PSHOME "Modules\$module\$module.psd1"
    Import-Module -Name $modulePath -ErrorAction Stop
 }
}
$catalog=@{
 Claude=@('Claude','pzs8sxrjxfjjc','Anthropic, PBC',@('app\Claude.exe'))
 Codex=@('OpenAI.Codex','2p2nqsd0c76g0','OpenAI OpCo, LLC',@('app\Codex.exe','app\resources\codex.exe','app\resources\codex-code-mode-host.exe'))
 Muse=@('Facebook.Muse','8xx8rvfyw5nnt','',@('Muse.Root.exe','Muse.FileWorker.exe','Muse.ChromeHost.exe'))
}
$agFiles=@('Antigravity.exe','resources\bin\agy-desktop-helper.exe','resources\bin\agy-desktop-rtc.exe','resources\bin\language_server.exe','resources\bin\language_server_windows_x64.exe')
$agRoots=@("$env:LOCALAPPDATA\Programs\Antigravity","$env:ProgramFiles\Antigravity")
$store=Join-Path $env:ProgramFiles 'WindowsApps'
function Get-Target([string]$Path) {
 foreach($app in $catalog.Keys){
    $name,$publisher,$signer,$files=$catalog[$app]
    $pattern='^'+[regex]::Escape("$store\$name")+'_(\d+\.\d+\.\d+\.\d+)_x64__'+$publisher+'\\(.+)$'
    if($Path -notmatch $pattern){continue}
    $version=[version]$Matches[1];$file=$Matches[2]
    if($file -notin $files){return}
    if(!$packages.ContainsKey($name)){$packages[$name]=Get-AppxPackage -Name $name}
    $pkg=$packages[$name]
    if(!$pkg -or $pkg.PackageFamilyName -ne "$($name)_$publisher" -or $pkg.Status -ne 'Ok'){return}
    if($app -ne 'Claude' -and $pkg.SignatureKind -ne 'Store'){return}
    if([version]$pkg.Version -lt $version){return}
    $root="$store\$($name)_$($pkg.Version)_x64__$publisher"
    if($pkg.InstallLocation -ne $root){return}
    return @{App=$app;Path="$root\$file";Signer=$signer}
 }
 foreach($base in $agRoots){
    if(!$Path.StartsWith("$base\",[StringComparison]::OrdinalIgnoreCase)){continue}
    $file=$Path.Substring($base.Length+1)
    if($file -notin $agFiles){return}
    $roots=@($agRoots|Where-Object {Test-Path -LiteralPath "$_\Antigravity.exe" -PathType Leaf})
    if($roots.Count -ne 1){return}
    $next="$($roots[0])\$file"
    if(!(Test-Path -LiteralPath $next) -and $file -like '*\language_server*'){
        $other=@($agFiles|Where-Object {$_ -like '*\language_server*' -and (Test-Path -LiteralPath "$($roots[0])\$_")})
        if($other.Count -eq 1){$next="$($roots[0])\$($other[0])"}
    }
    return @{App='Antigravity';Path=$next;Signer='Google LLC'}
 }
}
function Get-Plan {
 $packages=@{}
 $rules=@(Get-NetFirewallRule -PolicyStore PersistentStore |Where-Object {$_.Enabled -eq 'True' -and $_.Action -eq 'Block' -and $_.Direction -eq 'Outbound'})
 if(!$rules.Count){return}
 foreach($filter in ($rules|Get-NetFirewallApplicationFilter)){
    $old=$filter.Program
    if(!$old -or $filter.Package -or $filter.InstanceID -notmatch '^[a-zA-Z0-9_.{}-]+$'){continue}
    $target=Get-Target $old
    if(!$target -or $old -eq $target.Path){continue}
    if($target.App -eq 'Antigravity' -and (Test-Path -LiteralPath $old -PathType Leaf)){continue}
    if(Get-Process -Name ([IO.Path]::GetFileNameWithoutExtension($old)) -ErrorAction SilentlyContinue|Where-Object Path -eq $old){throw 'Previous process still running'}
    if(!(Test-Path -LiteralPath $target.Path -PathType Leaf)){throw 'Missing target'}
    if($target.Signer){
        $sig=Get-AuthenticodeSignature -LiteralPath $target.Path
        if($sig.Status -ne 'Valid' -or $sig.SignerCertificate.GetNameInfo('SimpleName',$false) -ne $target.Signer){throw 'Signer mismatch'}
    }
    [pscustomobject][ordered]@{App=$target.App;Name=$filter.InstanceID;Old=$old;New=$target.Path}
 }
}
function Read-Block($Item,$Policy){
 $rule=Get-NetFirewallRule -Name $Item.Name -PolicyStore $Policy
 if(@($rule).Count -ne 1 -or $rule.Action -ne 'Block' -or $rule.Direction -ne 'Outbound' -or $rule.Enabled -ne 'True' -or $rule.PrimaryStatus -ne 'OK'){throw 'Unexpected rule'}
 return ($rule|Get-NetFirewallApplicationFilter).Program
}
function Undo-Plan($Items) {
 $failed=$false
 foreach($item in $Items){
    try{
        if((Read-Block $item PersistentStore) -eq $item.New){
            Set-NetFirewallRule -Name $item.Name -PolicyStore PersistentStore -Program $item.Old
            if((Read-Block $item PersistentStore) -ne $item.Old){throw 'Restore failed'}
        }
    }catch{$failed=$true}
 }
 if($failed){throw 'Rollback incomplete'}
}
function Set-Plan($Items) {
 foreach($item in $Items){
    if((Read-Block $item PersistentStore) -ne $item.Old -or (Read-Block $item ActiveStore) -ne $item.Old){throw 'Rule changed'}
    Set-NetFirewallRule -Name $item.Name -PolicyStore PersistentStore -Program $item.New
    if((Read-Block $item ActiveStore) -ne $item.New -or (Read-Block $item PersistentStore) -ne $item.New){throw 'Verification failed'}
 }
}
if($Library){return}
$plan=@(Get-Plan|Sort-Object Name)
$json=ConvertTo-Json -InputObject $plan -Compress
$hash=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($json))).Replace('-','')
if($Audit){$plan.App|Sort-Object -Unique;return}
if(!$Watch -and !$Apply){[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);ConvertTo-Json -InputObject @{hash=$hash;items=$plan} -Depth 4 -Compress;return}
if(!$plan.Count -or $hash -ne $Expected -or $plan.Count -gt 16){throw 'Plan changed or too large'}
if(!([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole('Administrators'))){throw 'Administrator required'}
if($Watch){
    $done=[Threading.EventWaitHandle]::OpenExisting("Local\PWDone$Id")
    $armed=[Threading.EventWaitHandle]::OpenExisting("Local\PWReady$Id")
    $null=$armed.Set()
    if(!$done.WaitOne(120000)){Undo-Plan $plan}
    exit 0
}
$mutex=[Threading.Mutex]::new($false,'Local\ProxyWatchPathRepair')
if(!$mutex.WaitOne(0)){throw 'Busy'}
$Id=[guid]::NewGuid()
$dir=Join-Path $env:LOCALAPPDATA 'ProxyWatch\Backups'
$null=New-Item -ItemType Directory -Path $dir -Force
$json|Set-Content -LiteralPath "$dir\$Id.json" -Encoding UTF8
$done=[Threading.EventWaitHandle]::new($false,'ManualReset',"Local\PWDone$Id")
$armed=[Threading.EventWaitHandle]::new($false,'ManualReset',"Local\PWReady$Id")
$guard=Start-Process "$PSHOME\powershell.exe" -ArgumentList "-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File ""$PSCommandPath"" -Watch -Id $Id -Expected $hash" -PassThru -WindowStyle Hidden
if(!$armed.WaitOne(60000) -or $guard.HasExited){throw 'Watchdog unavailable'}
try{
    Set-Plan $plan
    if($guard.HasExited){throw 'Watchdog exited'}
    $null=$done.Set()
}catch{
    Undo-Plan $plan
    $null=$done.Set()
    throw
}finally{$mutex.ReleaseMutex()}
