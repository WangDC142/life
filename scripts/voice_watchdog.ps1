param(
    [Parameter(Mandatory = $true)]
    [int]$ParentPid,

    [Parameter(Mandatory = $true)]
    [string]$ServerUrl
)

$ErrorActionPreference = "SilentlyContinue"

while (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue) {
    Start-Sleep -Seconds 2
}

$baseUrl = $ServerUrl.TrimEnd("/")
$exitUrl = "$baseUrl/control?command=exit"
try {
    Invoke-WebRequest -UseBasicParsing -Uri $exitUrl -TimeoutSec 5 | Out-Null
} catch {
}
