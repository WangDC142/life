param(
    [string]$EnvName = "life-gpt-sovits",
    [int]$Port = 9880
)

$ErrorActionPreference = "Stop"
$repo = Resolve-Path (Join-Path $PSScriptRoot "..\integrations\gpt_sovits")
Set-Location $repo

conda run -n $EnvName python api_v2.py -a 127.0.0.1 -p $Port -c GPT_SoVITS/configs/tts_infer.yaml
