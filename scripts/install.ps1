# Activate a reviewed local checkout, or an already built package.
[CmdletBinding()]
param(
  [ValidateSet('codex','agy','both')][string]$Target = 'both',
  [string]$Bundle,
  [switch]$All,
  [switch]$Adopt,
  [switch]$Apply,
  [switch]$Check
)
$ErrorActionPreference = 'Stop'
$tool = Join-Path $PSScriptRoot 'workskills.py'
$parameters = @('install','--target',$Target)
if ($Check) {
  if ($Apply -or $Adopt -or $Bundle) {throw 'Check cannot modify a deployment.'}
  $parameters[0] = 'check'
}
if ($All) { $parameters += '--all' }
if ($Adopt) { $parameters += '--adopt' }
if ($Bundle) { $parameters += @('--bundle',$Bundle) }
if ($Apply) { $parameters += '--apply' }
& python -I -B $tool @parameters
if ($LASTEXITCODE -ne 0) { throw "work-skills failed with exit code $LASTEXITCODE" }
