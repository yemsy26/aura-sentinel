# Firma un instalador ya construido y escribe el latest.json que Aura consulta para actualizarse.
# La clave privada y su contraseña las tiene quien publica: la contraseña se pide aquí y no se guarda.
param(
  [Parameter(Mandatory)][string]$Instalador,
  [Parameter(Mandatory)][string]$Version,
  [string]$Clave = "$env:USERPROFILE\.tauri\aura-sentinel.key"
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Clave)) { throw "No encuentro la clave privada en $Clave" }
if (-not $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD) {
  $segura = Read-Host "Contrasena de la clave de firma" -AsSecureString
  $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($segura))
}
Push-Location (Split-Path $PSScriptRoot)
try { & npx --no-install tauri signer sign -f $Clave $Instalador | Out-Null } finally {
  Pop-Location
  Remove-Item Env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD
}
if ($LASTEXITCODE -ne 0) { throw 'No se pudo firmar el instalador' }
$datos = [ordered]@{
  version   = $Version
  pub_date  = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  platforms = @{ 'windows-x86_64' = [ordered]@{
      signature = (Get-Content -LiteralPath "$Instalador.sig" -Raw).Trim()
      url       = "https://github.com/yemsy26/aura-sentinel/releases/download/v$Version/$(Split-Path $Instalador -Leaf)"
    } }
}
$destino = Join-Path (Split-Path $Instalador) 'latest.json'
[IO.File]::WriteAllText($destino, ($datos | ConvertTo-Json -Depth 5))
Write-Host "Firmado. Escrito $destino"
