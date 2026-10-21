<#
.SYNOPSIS
    Push a repo that lives in WSL using Windows git over HTTPS (WSL's own network to GitHub is unreliable).
    .\scripts\push_wsl_repo.ps1 <wsl path> [branch]     e.g. /home/wjc/src/github/etf  main
#>
param([Parameter(Mandatory = $true)][string]$WslPath, [string]$Branch = "")
$unc = "\\wsl.localhost\Ubuntu-24.04" + ($WslPath -replace "/", "\")
if (-not $Branch) { $Branch = (git -C $unc branch --show-current) }
$url = (git -C $unc remote get-url origin) -replace "^git@github.com:", "https://github.com/"
Write-Host "push $unc  $Branch  ->  $url"
git -C $unc push $url $Branch
