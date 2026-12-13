$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path (Join-Path $repo "src\ch5_llm_semantics"))) {
    $repo = (Resolve-Path "$PSScriptRoot\..\..").Path
}
$python = Join-Path $repo ".venv\Scripts\python.exe"
$env:PYTHONPATH = "$(Join-Path $repo 'src');$PSScriptRoot"
& $python -m ch5_supp_wfs @args
exit $LASTEXITCODE
