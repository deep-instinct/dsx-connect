param(
    [Parameter(Mandatory = $true)]
    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Leaf })]
    [string]$Path,
    [string]$BaseUrl = 'http://10.150.0.9:5000'
)

$ErrorActionPreference = 'Stop'
$result = Invoke-RestMethod -Method Post `
    -Uri ($BaseUrl.TrimEnd('/') + '/scan/binary/v2') `
    -ContentType 'application/octet-stream' `
    -InFile (Resolve-Path -LiteralPath $Path).Path `
    -TimeoutSec 120
$result | ConvertTo-Json -Depth 20
