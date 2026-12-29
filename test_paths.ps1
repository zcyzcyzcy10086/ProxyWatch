# In-memory fixtures only. Never modify Windows rules.
. "$PSScriptRoot\RepairPaths.ps1" -Library
function Assert-Case($valid,$label){if(!$valid){throw "Failed $label"}}
if($PSVersionTable.PSEdition -eq 'Desktop'){
    $nativeModules=Join-Path $PSHOME 'Modules'
    Assert-Case ((Get-Command Get-AuthenticodeSignature).Module.Path.StartsWith($nativeModules,[StringComparison]::OrdinalIgnoreCase)) 'signature module resolution'
    Assert-Case ((Get-Command Get-NetFirewallRule).Module.Path.StartsWith($nativeModules,[StringComparison]::OrdinalIgnoreCase)) 'firewall module resolution'
}
$packages=@{}
foreach($app in $catalog.Keys){
    $name,$publisher,$signer,$files=$catalog[$app]
    $location="$store\$($name)_2.0.0.0_x64__$publisher"
    $packages[$name]=[pscustomobject]@{PackageFamilyName="$($name)_$publisher";Status='Ok';SignatureKind='Store';Version='2.0.0.0';InstallLocation=$location}
    foreach($file in $files){
        $before="$store\$($name)_1.0.0.0_x64__$publisher\$file"
        Assert-Case ((Get-Target $before).Path -eq "$location\$file") $file
        Assert-Case (!(Get-Target ($before.Replace('1.0.0.0','3.0.0.0')))) 'downgrade'
        Assert-Case (!(Get-Target "$before.bak")) 'unknown file'
        Assert-Case (!(Get-Target ($before.Replace($publisher,'foreign')))) 'publisher'
    }
}
function Test-Path($LiteralPath,$PathType){return $LiteralPath.StartsWith($agRoots[1])}
foreach($file in $agFiles){
    Assert-Case ((Get-Target "$($agRoots[0])\$file").Path -eq "$($agRoots[1])\$file") $file
}
$mock=@{one='a';two='b';other='unrelated'}
function Read-Block($Item,$Policy){return $mock[$Item.Name]}
function Set-NetFirewallRule($Name,$PolicyStore,$Program){
    if($Name -eq 'two' -and $Program -eq 'B2'){throw 'simulated'}
    $mock[$Name]=$Program
}
$items=@(@{Name='one';Old='a';New='A2'},@{Name='two';Old='b';New='B2'})
try{Set-Plan $items;throw 'Failure was not detected'}catch{if($_.Exception.Message -ne 'simulated'){throw};Undo-Plan $items}
Assert-Case ($mock.one -eq 'a' -and $mock.two -eq 'b' -and $mock.other -eq 'unrelated') 'rollback'
Set-Plan @($items[0])
Assert-Case ($mock.one -eq 'A2') 'update'
$mock.one='third-party'
Undo-Plan $items
Assert-Case ($mock.one -eq 'third-party') 'conflict'
'Path resolution and rollback OK'
