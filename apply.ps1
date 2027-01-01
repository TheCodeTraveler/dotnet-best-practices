#!/usr/bin/env pwsh
<#
.SYNOPSIS
Applies layers of the best practices repo to a repo, or updates the ones it already has.

.DESCRIPTION
Run it from the root of the repo that takes the rules, on a clean working tree.
The changes are staged, never committed. Exit code 1 means a person has something to merge or fix.
What the repo changed is never overwritten. Files listed under ownFiles in the record are left alone.

.EXAMPLE
pwsh ../dotnet-best-practices/apply.ps1 -Layers every-repo,github,dotnet

.EXAMPLE
pwsh ../dotnet-best-practices/apply.ps1
Updates the layers that the repo already has.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    # Which layers to add. Layers that the repo already has are always updated.
    [string[]] $Layers,
    # URL or path of the best practices repo. By default the repo that holds this script.
    [string] $Source = $PSScriptRoot,
    # Branch, tag or full commit id of the best practices repo to take.
    [string] $Ref = 'main'
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
# Without this a crash ends with 1, which says that a person has something to merge.
trap {
    [Console]::Error.WriteLine("apply.ps1 failed: $_")
    exit 2
}

$recordFile = '.github/best-practices.json'
# Root folder or file names that a repo may already have somewhere else.
$communityFolders = '', '.github', 'docs'
$communityFiles = 'CONTRIBUTING.md', 'SECURITY.md', 'PULL_REQUEST_TEMPLATE.md'
$folderWideFiles = 'Directory.Build.props', 'Directory.Build.targets', 'Directory.Packages.props', '.editorconfig', 'global.json', 'NuGet.config'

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

# Where each file of these layers is in that commit of the best practices repo.
function Get-SourcePaths([string] $commit, [string[]] $layerNames) {
    $sourcePaths = @{}
    foreach ($layer in $layerNames) {
        foreach ($file in @(git -c core.quotePath=false ls-tree -r --name-only "${commit}:layers/$layer")) {
            $sourcePaths[$file] = "layers/$layer/$file"
        }
    }
    $sourcePaths
}

# The files of several layers as one tree, so that a file that moved between layers isn't a removal.
# Files take the upper and lower case that the repo uses, because 'git apply' matches paths exactly.
function New-LayerTree([string] $commit, [string[]] $layerNames, [Collections.Generic.Dictionary[string, string]] $trackedFiles) {
    $previousIndex = $env:GIT_INDEX_FILE
    $env:GIT_INDEX_FILE = Join-Path ([IO.Path]::GetTempPath()) "layers-$([Guid]::NewGuid().ToString('n'))"
    try {
        foreach ($layer in $layerNames) {
            git rev-parse --verify --quiet "${commit}:layers/$layer" | Out-Null
            if ($LASTEXITCODE) { continue }
            git read-tree --prefix= "${commit}:layers/$layer"
            if ($LASTEXITCODE) { Stop-WithMessage "Two layers of commit $commit carry the same file." }
        }
        foreach ($entry in @(git -c core.quotePath=false ls-files --stage)) {
            $attributes, $path = $entry -split "`t", 2
            $mode, $blob, $null = $attributes -split ' '
            $repoPath = $null
            if ($trackedFiles.TryGetValue($path, [ref] $repoPath) -and $repoPath -cne $path) {
                git update-index --force-remove -- $path
                git update-index --add --cacheinfo "$($mode),$($blob),$repoPath"
            }
        }
        git write-tree
    }
    finally {
        Remove-Item -LiteralPath $env:GIT_INDEX_FILE -ErrorAction Ignore
        $env:GIT_INDEX_FILE = $previousIndex
    }
}

# Files of the repo that can stop a new file from counting.
function Find-Rival([string] $path, [string[]] $trackedFiles) {
    $name = Split-Path $path -Leaf
    $folder = "$(Split-Path $path)".Replace('\', '/')
    foreach ($file in $trackedFiles) {
        if ($file -eq $path -or (Split-Path $file -Leaf) -ne $name) { continue }
        $otherFolder = "$(Split-Path $file)".Replace('\', '/')
        $isSecondCommunityFile = $name -in $communityFiles -and $folder -in $communityFolders -and $otherFolder -in $communityFolders
        $isInSubfolder = $name -in $folderWideFiles -and !$folder -and $otherFolder
        # MSBuild reads only the nearest of these files. One that imports the file above it is fine.
        if ($isInSubfolder -and $name -like 'Directory.*' -and (Get-Content -LiteralPath $file -Raw -ErrorAction Ignore) -match "<Import\s[^>]*$([regex]::Escape($name))") { continue }
        if ($isSecondCommunityFile -or $isInSubfolder) { $file }
    }
}

$prefix = git rev-parse --show-prefix 2>$null
if ($LASTEXITCODE) { Stop-WithMessage "This folder isn't a git repo. Run 'git init' first." }
if ($prefix) { Stop-WithMessage 'Run this from the root of the repo.' }
$uncommitted = @(git status --porcelain)
if ($uncommitted) {
    Stop-WithMessage "The working tree has changes. Commit or stash them first ('git stash -u' takes new files too).`n$(($uncommitted | Select-Object -First 10) -join "`n")"
}

git fetch --quiet --no-tags $Source $Ref
if ($LASTEXITCODE) { Stop-WithMessage "Can't read '$Ref' of '$Source'." }
# An annotated tag has its own id, and the record needs the commit.
$new = git rev-parse --verify --quiet 'FETCH_HEAD^{commit}'
if ($LASTEXITCODE) {
    Stop-WithMessage "Git didn't take '$Ref' of '$Source'. If that is a shallow clone, run 'git fetch --unshallow' in it and try again."
}

$record = [pscustomobject]@{ commit = $null; layers = @() }
if (Test-Path -LiteralPath $recordFile) {
    $json = Get-Content -LiteralPath $recordFile -Raw
    try { $record = $json | ConvertFrom-Json }
    catch { Stop-WithMessage "$recordFile isn't valid JSON. Fix it and try again. $($_.Exception.Message)" }
}
$recordedLayers = @($record.layers | Where-Object { $_ })
$requestedLayers = @($Layers -split ',' | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
$allLayers = @(@($recordedLayers) + @($requestedLayers) | Select-Object -Unique)
# Files that this repo keeps as its own.
$ownFiles = [Collections.Generic.List[string]] @($record.ownFiles | Where-Object { $_ })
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
$ownChanged = [Collections.Generic.List[string]]::new()
$forAPerson = [Collections.Generic.List[string]]::new()

$missingLayers = @($recordedLayers | Where-Object { $_ -cnotin $availableLayers })
$presentLayers = @($allLayers | Where-Object { $_ -cin $availableLayers })
foreach ($layer in $missingLayers) {
    $forAPerson.Add("$recordFile  (the layer '$layer' isn't in the best practices repo any more. Its files are kept. Remove it from this file. Layers now: $($availableLayers -join ', '))")
}

$oldLayers = @($record.commit ? ($recordedLayers | Where-Object { $_ -cin $availableLayers }) : @())
$oldSourcePaths = Get-SourcePaths $record.commit $oldLayers
$newSourcePaths = Get-SourcePaths $new $presentLayers
$oldTree = New-LayerTree $record.commit $oldLayers $tracked
$newTree = New-LayerTree $new $presentLayers $tracked
# diff-tree ignores the user's diff settings, which would change the paths or the format of a patch.
$differences = @(git -c core.quotePath=false diff-tree -r --name-status --no-renames $oldTree $newTree)

foreach ($difference in $differences) {
    $status, $path = $difference -split "`t", 2
    $newSource = "$($new.Substring(0, 12)):$($newSourcePaths[$path])"
    $showNewFile = "git show $newSource"
    $existingPath = $null
    $isTracked = $tracked.TryGetValue($path, [ref] $existingPath)

    if ($path -in $ownFiles) {
        $howToSee = if ($status -eq 'D') { 'removed from the layer' }
        elseif ($status -eq 'A') { "See it: $showNewFile" }
        else { "See the change: git diff $($record.commit.Substring(0, 12)):$($oldSourcePaths[$path]) $newSource" }
        $ownChanged.Add("$path  ($howToSee)")
        continue
    }

    if ($status -eq 'A') {
        foreach ($rival in Find-Rival $path @($tracked.Values)) {
            $forAPerson.Add("$rival  (this repo also has $path now. Check which one counts, and merge them)")
        }
    }

    if ($status -eq 'A' -and ($isTracked -or (Test-Path -LiteralPath $path))) {
        $existingPath ??= $path
        if ((git rev-parse "${newTree}:$path") -eq (git hash-object -- $existingPath)) {
            $skipped.Add("$existingPath  (already the same)")
        }
        else {
            $forAPerson.Add("$existingPath  (this repo has its own, now listed under ownFiles. See the new one: $showNewFile)")
            $ownFiles.Add($existingPath)
        }
        continue
    }

    if ($status -ne 'A' -and !$isTracked) {
        if ($status -ne 'D') { $skipped.Add("$path  (this repo removed it)") }
        continue
    }

    $patch = New-TemporaryFile
    git diff-tree -r -p --binary --full-index --no-renames "--output=$patch" $oldTree $newTree -- ":(top,literal)$path"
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
        $forAPerson.Add("$path  (conflict: both sides changed the same or neighboring lines. Edit the file, then 'git add' it)")
    }
    elseif ($status -eq 'D') {
        $forAPerson.Add("$path  (removed from the layer, but changed here: kept. Delete it if you don't need it)")
    }
    else {
        $forAPerson.Add("$path  (could not be applied. See the new one: $showNewFile)")
    }
}

# Without an import, the checks in a layer's MSBuild part are off and nothing else says so.
$msbuildFiles = @(git -c core.quotePath=false ls-files -- '*.props' '*.targets' '*proj' | Select-Object -Unique)
$imports = @($msbuildFiles | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | ForEach-Object { (Get-Content -LiteralPath $_ -Raw) -replace '(?s)<!--.*?-->' }) -join "`n"
foreach ($part in @(git -c core.quotePath=false ls-files -- 'eng/*.layer.props' 'eng/*.layer.targets' | Select-Object -Unique)) {
    $layerName, $null, $kind = (Split-Path $part -Leaf).Split('.')
    if ($imports -notmatch "<Import\s[^>]*(\*|$([regex]::Escape($layerName)))\.layer\.$kind") {
        $forAPerson.Add("$part  (nothing imports it, so it does nothing. Import eng/*.layer.$kind in your Directory.Build.$kind, add the 'dotnet' layer if this repo doesn't have it, or delete the file)")
    }
}

New-Item -ItemType Directory -Force (Split-Path $recordFile) | Out-Null
$recordJson = [ordered]@{ commit = $new; layers = @($allLayers); ownFiles = @($ownFiles) } | ConvertTo-Json
Set-Content -LiteralPath $recordFile ($recordJson.ReplaceLineEndings("`n") + "`n") -NoNewline
# With core.safecrlf git refuses the file, and the next update needs it in the commit.
git -c core.safecrlf=false add -f -- $recordFile
if ($LASTEXITCODE) { $forAPerson.Add("$recordFile  (couldn't be staged. When other files are listed as not applied, undo this run with 'git reset --hard' and try again. Otherwise 'git add' it)") }

$sinceLastUpdate = [Collections.Generic.List[string]]::new()
if ($record.commit) {
    # The update bot opens no pull request for an empty list, so a fix in a layer's bot alone would never reach the repo.
    $layerFolders = @($allLayers | ForEach-Object { "layers/$_"; "bots/$_" })
    foreach ($line in @(git log --no-show-signature --abbrev=12 --format='%h %s' "$($record.commit)..$new" -- $layerFolders)) {
        $sinceLastUpdate.Add($line)
    }
}

"From $Ref at $($new.Substring(0, 12)) ($(git show --no-patch --no-show-signature --format=%cs $new))"
"Layers: $($allLayers -join ', ')"
Write-Group 'Changes to these layers since the last update' $sinceLastUpdate
Write-Group 'Added' $added
Write-Group 'Changed' $changed
Write-Group 'Removed' $removed
Write-Group 'Skipped' $skipped
Write-Group 'Your own files that changed in the best practices repo. They were left alone' $ownChanged
Write-Group 'A person must look at these before the commit' $forAPerson
''
if ($forAPerson.Count) { exit 1 }
if ($added.Count -or $changed.Count -or $removed.Count) { "The changes are staged. Review them with 'git diff --cached', then commit." }
elseif (git status --porcelain) { "No file changes. Commit $recordFile." }
else { 'Already up to date.' }
exit 0
