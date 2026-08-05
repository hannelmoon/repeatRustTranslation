param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$InputFile
)

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$inputPath = Resolve-Path -LiteralPath $InputFile -ErrorAction Stop
$outputPath = [System.IO.Path]::ChangeExtension($inputPath.Path, ".json")

$keyArgs = @{
    stdout      = $false
    output_file = $outputPath
    pretty_print = $true
} | ConvertTo-Json -Compress

$oldKeyArgs = $env:KEY_ARGS
$oldPrimaryPackage = $env:CARGO_PRIMARY_PACKAGE

try {
    $env:KEY_ARGS = $keyArgs
    $env:CARGO_PRIMARY_PACKAGE = "1"

    Push-Location $projectRoot
    & cargo run -p cargo-key --bin key-rustc -- `
        rustc --crate-type lib --edition 2024 $inputPath.Path
    $exitCode = $LASTEXITCODE
    Pop-Location

    if ($exitCode -ne 0) {
        exit $exitCode
    }

    Write-Host "Wrote $outputPath"
}
finally {
    if ($null -eq $oldKeyArgs) {
        Remove-Item Env:KEY_ARGS -ErrorAction SilentlyContinue
    } else {
        $env:KEY_ARGS = $oldKeyArgs
    }

    if ($null -eq $oldPrimaryPackage) {
        Remove-Item Env:CARGO_PRIMARY_PACKAGE -ErrorAction SilentlyContinue
    } else {
        $env:CARGO_PRIMARY_PACKAGE = $oldPrimaryPackage
    }
}
