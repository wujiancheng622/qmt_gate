$Version = $args[0]
$Root = "C:\QMT-bridge"
$ReleaseDir = "$Root\releases\$Version"
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
Copy-Item -Recurse -Force "$PSScriptRoot\..\..\src" "$ReleaseDir\src"
Copy-Item -Force "$PSScriptRoot\..\..\pyproject.toml" "$ReleaseDir\pyproject.toml"
Copy-Item -Force "$PSScriptRoot\..\..\uv.lock" "$ReleaseDir\uv.lock"
Copy-Item -Recurse -Force "$PSScriptRoot\..\..\scripts" "$ReleaseDir\scripts"
if (Test-Path "$Root\current") { Remove-Item -Recurse -Force "$Root\current" }
Copy-Item -Recurse -Force "$ReleaseDir" "$Root\current"
