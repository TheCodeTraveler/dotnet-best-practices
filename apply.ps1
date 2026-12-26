#!/usr/bin/env pwsh
<#
.SYNOPSIS
Applies layers of the best practices repo to a repo, or updates the ones it already has.

.DESCRIPTION
Run it from the root of the repo that takes the rules, on a clean working tree.
The changes are staged, never committed. Exit code 1 means a person has something to merge.

.EXAMPLE
pwsh ../best-practices/apply.ps1 -Layers every-repo,github,dotnet

.EXAMPLE
pwsh ../best-practices/apply.ps1
Updates the layers that the repo already has.
#>
[CmdletBinding()]
param(
    # Which layers to add. Layers that the repo already has are always updated.
    [string[]] $Layers,
    # URL or path of the best practices repo. By default the repo that holds this script.
    [string] $Source = $PSScriptRoot,
    # Branch of the best practices repo to take.
    [string] $Ref = 'main'
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

$recordFile = '.github/best-practices.json'
$emptyTree = '4b825dc642cb6eb9a060e54bf8d69288fbee4904'

function Stop-WithMessage([string] $message) {
    [Console]::Error.WriteLine($message)
    exit 2
}

function Write-Group([string] $title, [Collections.Generic.List[string]] $items) {
    if ($items.Count -eq 0) { return }
    ''
    "$title ($($items.Count))"
    $items | ForEach-Object { "  $_" }
}

$prefix = git rev-parse --show-prefix 2>$null
if ($LASTEXITCODE) { Stop-WithMessage "This folder isn't a git repo. Run 'git init' first." }
if ($prefix) { Stop-WithMessage 'Run this from the root of the repo.' }
if (git status --porcelain) { Stop-WithMessage 'The working tree has changes. Commit or stash them first.' }

git fetch --quiet --no-tags $Source $Ref
if ($LASTEXITCODE) { Stop-WithMessage "Can't read '$Ref' of '$Source'." }
$new = git rev-parse FETCH_HEAD

$record = (Test-Path $recordFile) ? (Get-Content $recordFile -Raw | ConvertFrom-Json) : [pscustomobject]@{ commit = $null; layers = @() }
$recordedLayers = @($record.layers | Where-Object { $_ })
$requestedLayers = @($Layers -split ',' | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
$allLayers = @(@($recordedLayers) + @($requestedLayers) | Select-Object -Unique)
$availableLayers = @(git ls-tree -d --name-only "${new}:layers")

$unknownLayers = @($requestedLayers | Where-Object { $_ -cnotin $availableLayers -and $_ -cnotin $recordedLayers })
if ($unknownLayers -or !$allLayers) {
    $problem = $unknownLayers ? "Unknown layer: $($unknownLayers -join ', ')." : 'Say which layers to apply with -Layers.'
    Stop-WithMessage "$problem Layers: $($availableLayers -join ', ')."
}

if ($record.commit) {
    git merge-base --is-ancestor $record.commit $new 2>$null
    if ($LASTEXITCODE) {
        Stop-WithMessage "$recordFile says this repo was updated from commit $($record.commit), which isn't in the history of '$Ref' of '$Source'. Pull the newest best practices repo and try again."
    }
}

# Ignoring case, because Windows and macOS see pull_request_template.md and PULL_REQUEST_TEMPLATE.md as one file.
$tracked = [Collections.Generic.Dictionary[string, string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($file in @(git -c core.quotePath=false ls-files)) { $tracked[$file] = $file }

$added = [Collections.Generic.List[string]]::new()
$changed = [Collections.Generic.List[string]]::new()
$removed = [Collections.Generic.List[string]]::new()
$skipped = [Collections.Generic.List[string]]::new()
$forAPerson = [Collections.Generic.List[string]]::new()

foreach ($layer in $allLayers) {
    $old = $layer -cin $recordedLayers ? $record.commit : $emptyTree
    $differences = @(git -c core.quotePath=false diff --name-status --no-renames "--relative=layers/$layer/" $old $new)

    foreach ($difference in $differences) {
        $status, $path = $difference -split "`t", 2
        $newFile = "layers/$layer/$path"
        $showNewFile = "git show $($new.Substring(0, 12)):$newFile"
        $existingPath = $null
        $isTracked = $tracked.TryGetValue($path, [ref] $existingPath)

        if ($status -eq 'A' -and ($isTracked -or (Test-Path -LiteralPath $path))) {
            $existingPath ??= $path
            if ((git rev-parse "${new}:$newFile") -eq (git hash-object -- $existingPath)) {
                $skipped.Add("$existingPath  (already the same)")
            }
            else {
                $forAPerson.Add("$existingPath  (this repo has its own. See the new one: $showNewFile)")
            }
            continue
        }

        if ($status -ne 'A' -and !$isTracked) {
            if ($status -ne 'D') { $skipped.Add("$path  (this repo removed it)") }
            continue
        }

        $patch = New-TemporaryFile
        git diff --binary --full-index --no-renames "--relative=layers/$layer/" "--output=$patch" $old $new -- ":(top,literal)$newFile"
        # One patch per file: git applies a patch completely or not at all.
        git apply --3way --whitespace=nowarn $patch.FullName 2>$null
        $applied = $LASTEXITCODE -eq 0
        Remove-Item -LiteralPath $patch.FullName

        if ($applied) {
            switch ($status) {
                'A' { $added.Add($path) }
                'D' { $removed.Add($path) }
                default { $changed.Add($path) }
            }
        }
        elseif (git ls-files --unmerged -- $path) {
            $forAPerson.Add("$path  (conflict: both sides changed the same lines. Edit the file, then 'git add' it)")
        }
        elseif ($status -eq 'D') {
            $forAPerson.Add("$path  (removed from the layer, but changed here: kept. Delete it if you don't need it)")
        }
        else {
            $forAPerson.Add("$path  (could not be applied. See the new one: $showNewFile)")
        }
    }
}

New-Item -ItemType Directory -Force (Split-Path $recordFile) | Out-Null
$recordJson = [ordered]@{ commit = $new; layers = @($allLayers) } | ConvertTo-Json
Set-Content $recordFile ($recordJson.ReplaceLineEndings("`n") + "`n") -NoNewline
git add -f -- $recordFile

"Layers: $($allLayers -join ', ')"
Write-Group 'Added' $added
Write-Group 'Changed' $changed
Write-Group 'Removed' $removed
Write-Group 'Skipped' $skipped
Write-Group 'A person must merge these before the commit' $forAPerson
''
if ($forAPerson.Count) { exit 1 }
if ($added.Count -or $changed.Count -or $removed.Count) { "The changes are staged. Review them with 'git diff --cached', then commit." }
elseif (git status --porcelain) { "No file changes. Commit $recordFile." }
else { 'Already up to date.' }
exit 0
