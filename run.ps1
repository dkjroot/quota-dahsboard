$app = Join-Path $PSScriptRoot 'app.py'
$launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue

if ($launcher) {
    & $launcher.Source -3 $app @args
} else {
    $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue
    if (-not $python) {
        Write-Error 'Install Python 3.10 or newer and make sure py.exe or python.exe is on your PATH.'
        exit 1
    }
    & $python.Source $app @args
}

exit $LASTEXITCODE
