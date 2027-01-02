#!/usr/bin/env pwsh
<#
.SYNOPSIS
Applies layers of the best practices repo to a repo, or updates the ones it already has.

.DESCRIPTION
Run it from the root of the repo that takes the rules, on a clean working tree.
The changes are staged, never committed. Exit code 1 means a person has something to merge or fix.
What the repo changed is never overwritten. Files listed under ownFiles in the record are left alone.
A layer's files can live at paths of your choice. The record keeps them under paths.

.EXAMPLE
pwsh ../dotnet-best-practices/apply.ps1 -Layers every-repo,github,dotnet

.EXAMPLE
pwsh ../dotnet-best-practices/apply.ps1
Updates the layers that the repo already has.

.EXAMPLE
pwsh ../dotnet-best-practices/apply.ps1 -Move tests/DeviceTests=test/Device
Moves a layer's folder, remembers that, and updates.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    # Which layers to add. Layers that the repo already has are always updated.
    [string[]] $Layers,
    # Folders or files of the layers to keep at other paths, each as <path in the layer>=<path in this repo>.
    [string[]] $Move,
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

# A path from the root of the repo with forward slashes, as git writes it. Nothing when it points anywhere else.
function Format-RepoPath([string] $path) {
    $formatted = $path.Trim().Replace('\', '/') -replace '^(\./)+' -replace '/+$'
    # Counted, because one empty name alone would read as false.
    if ($formatted -notmatch '^[A-Za-z]:' -and !@($formatted.Split('/') | Where-Object { $_ -in '', '.', '..', '.git' }).Count) { $formatted }
}

# The 'paths' of a record: a folder or file of the layers, and where this repo keeps it.
function Read-Paths($record, [switch] $SkipBadEntries) {
    $paths = [Collections.Generic.Dictionary[string, string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($entry in $record.paths.PSObject.Properties) {
        $layerPath = Format-RepoPath $entry.Name
        $repoPath = Format-RepoPath $entry.Value
        if (!$layerPath -or !$repoPath -or !$paths.TryAdd($layerPath, $repoPath)) {
            if ($SkipBadEntries) { continue }
            Stop-WithMessage "Fix 'paths' in $recordFile. '$($entry.Name)': '$($entry.Value)' repeats an entry or points outside this repo. Write paths from the root, such as src/MyApp."
        }
    }
    $paths
}

# The longest entry that is the file or a folder above it wins.
function Resolve-RepoPath([string] $layerPath, [Collections.Generic.Dictionary[string, string]] $paths) {
    for ($entry = $layerPath; $entry; $entry = $entry.Substring(0, [Math]::Max(0, $entry.LastIndexOf('/')))) {
        $repoPath = $null
        if ($paths.TryGetValue($entry, [ref] $repoPath)) { return $repoPath + $layerPath.Substring($entry.Length) }
    }
    $layerPath
}

function Test-InFolder([string] $path, [string] $folder) {
    $path -eq $folder -or $path.StartsWith("$folder/", [StringComparison]::OrdinalIgnoreCase)
}

# Where each file of these layers is in that commit of the best practices repo, by its path in this repo.
function Get-SourcePaths([string] $commit, [string[]] $layerNames, [Collections.Generic.Dictionary[string, string]] $paths) {
    $sourcePaths = @{}
    foreach ($layer in $layerNames) {
        foreach ($file in @(git -c core.quotePath=false ls-tree -r --name-only "${commit}:layers/$layer")) {
            $repoPath = Resolve-RepoPath $file $paths
            if ($paths.Count -and $sourcePaths.ContainsKey($repoPath)) {
                Stop-WithMessage "'paths' puts two files at ${repoPath}: $($sourcePaths[$repoPath]) and layers/$layer/$file."
            }
            $sourcePaths[$repoPath] = "layers/$layer/$file"
        }
    }
    if ($paths.Count) {
        foreach ($repoPath in $sourcePaths.Keys) {
            for ($folder = $repoPath; $folder.Contains('/'); ) {
                $folder = $folder.Substring(0, $folder.LastIndexOf('/'))
                if ($sourcePaths.ContainsKey($folder)) { Stop-WithMessage "'paths' puts $folder both at a file and at a folder." }
            }
        }
    }
    $sourcePaths
}

# The files of several layers as one tree, so that a file that moved between layers isn't a removal.
# Files take the upper and lower case that the repo uses, because 'git apply' matches paths exactly.
function New-LayerTree([string] $commit, [string[]] $layerNames, [Collections.Generic.Dictionary[string, string]] $trackedFiles,
    [Collections.Generic.Dictionary[string, string]] $paths) {
    $previousIndex = $env:GIT_INDEX_FILE
    $env:GIT_INDEX_FILE = Join-Path ([IO.Path]::GetTempPath()) "layers-$([Guid]::NewGuid().ToString('n'))"
    try {
        foreach ($layer in $layerNames) {
            git rev-parse --verify --quiet "${commit}:layers/$layer" | Out-Null
            if ($LASTEXITCODE) { continue }
            git read-tree --prefix= "${commit}:layers/$layer"
            if ($LASTEXITCODE) { Stop-WithMessage "Two layers of commit $commit carry the same file." }
        }
        # All are removed before the first is added, so that an entry can take a path that another one leaves.
        $moved = @(foreach ($entry in @(git -c core.quotePath=false ls-files --stage)) {
                $attributes, $path = $entry -split "`t", 2
                $mode, $blob, $null = $attributes -split ' '
                $repoPath = Resolve-RepoPath $path $paths
                $trackedPath = $null
                if ($trackedFiles.TryGetValue($repoPath, [ref] $trackedPath)) { $repoPath = $trackedPath }
                if ($repoPath -cne $path) {
                    git update-index --force-remove -- $path
                    "$($mode),$($blob),$repoPath"
                }
            })
        foreach ($cacheInfo in $moved) { git update-index --add --cacheinfo $cacheInfo }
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
$paths = Read-Paths $record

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

# New files go into the folders of the repo also where an entry of 'paths' writes them with other upper and lower case.
$folders = [Collections.Generic.Dictionary[string, string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($file in $tracked.Values) {
    for ($folder = $file; $folder.Contains('/'); ) {
        $folder = $folder.Substring(0, $folder.LastIndexOf('/'))
        $folders[$folder] = $folder
    }
}
function Use-RepoCase([string] $path) {
    for ($folder = $path; $folder; $folder = $folder.Substring(0, [Math]::Max(0, $folder.LastIndexOf('/')))) {
        if ($folders.ContainsKey($folder)) { return $folders[$folder] + $path.Substring($folder.Length) }
    }
    $path
}
foreach ($entry in @($paths.Keys)) { $paths[$entry] = Use-RepoCase $paths[$entry] }

$moveEntries = @($Move -split ',' | Where-Object { "$_".Trim() })
# Every path that some layer has, now or at the last update, to catch a mistyped entry.
$currentLayerFiles = @()
$formerLayerFiles = @()
if ($paths.Count -or $moveEntries) {
    $currentLayerFiles = @(git -c core.quotePath=false ls-tree -r --name-only "${new}:layers") -replace '^[^/]+/'
    if ($record.commit) { $formerLayerFiles = @(git -c core.quotePath=false ls-tree -r --name-only "$($record.commit):layers") -replace '^[^/]+/' }
}
$goneEntries = @()
foreach ($entry in @($paths.Keys)) {
    if ($currentLayerFiles | Where-Object { Test-InFolder $_ $entry }) { continue }
    if (!($formerLayerFiles | Where-Object { Test-InFolder $_ $entry })) {
        Stop-WithMessage "'paths' in $recordFile has '$entry', which no layer has. Write the path as the layer has it."
    }
    $goneEntries += $entry
}

$newPaths = [Collections.Generic.Dictionary[string, string]]::new($paths, [StringComparer]::OrdinalIgnoreCase)
$takenFiles = @(foreach ($layer in $presentLayers) { @(git -c core.quotePath=false ls-tree -r --name-only "${new}:layers/$layer") })
$asked = @(foreach ($moveEntry in $moveEntries) {
        $from, $to = $moveEntry -split '=', 2
        $layerPath = Format-RepoPath $from
        $repoPath = Format-RepoPath $to
        if (!$layerPath -or !$repoPath) { Stop-WithMessage "-Move takes <path in the layer>=<path in this repo>, both from the root, not '$moveEntry'." }
        if (!($takenFiles | Where-Object { Test-InFolder $_ $layerPath })) {
            Stop-WithMessage "No layer that this repo takes has '$layerPath'. Write the path as the layer has it, also after an earlier -Move."
        }
        # 'git mv' would put the file into that folder. Here the right side is the whole new path.
        if ($to -match '[\\/]\s*$' -and $takenFiles -contains $layerPath) {
            Stop-WithMessage "$layerPath is a file. Write its whole new path, such as $repoPath/$(Split-Path $layerPath -Leaf)."
        }
        # A link can lead out of the repo, and git writes no file through one.
        for ($folder = $repoPath; $folder; $folder = $folder.Substring(0, [Math]::Max(0, $folder.LastIndexOf('/')))) {
            if ((Get-Item -LiteralPath $folder -Force -ErrorAction Ignore).LinkType) { Stop-WithMessage "Can't move $layerPath to ${repoPath}: $folder is a link." }
        }
        $current = Resolve-RepoPath $layerPath $paths
        if ($repoPath -eq $current -and $repoPath -cne $current) {
            Stop-WithMessage "-Move can't change only upper and lower case ($current to $repoPath). Rename it with 'git mv' in two steps."
        }
        $newPaths[$layerPath] = Use-RepoCase $repoPath
        $layerPath
    })

$oldSourcePaths = Get-SourcePaths $record.commit $oldLayers $newPaths
$newSourcePaths = Get-SourcePaths $new $presentLayers $newPaths

# The files of the layers that the repo took at the last update. Only these can be somewhere in the repo.
$formerFiles = @($oldSourcePaths.Values) -replace '^layers/[^/]+/'

# A file that is still where an earlier record had it means that 'paths' was changed by hand. The update would miss it.
if ($record.commit -and ($paths.Count -or (git log -1 --no-show-signature --format=%H '-S"paths"' -- $recordFile))) {
    $pastRecords = @{}
    foreach ($id in @(git log --no-show-signature --format=%H -- $recordFile)) {
        try { $past = git show "${id}:$recordFile" 2>$null | Out-String | ConvertFrom-Json }
        catch { continue }
        # A record without a commit was written by hand before the first run, so no file was ever there.
        if (!$past.commit) { continue }
        $json = $past.layers, $past.ownFiles, $past.paths | ConvertTo-Json -Compress
        if (!$pastRecords.ContainsKey($json)) { $pastRecords[$json] = @{ Layers = @($past.layers); OwnFiles = @($past.ownFiles); Paths = Read-Paths $past -SkipBadEntries } }
    }
    $places = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($file in $formerFiles) { [void] $places.Add((Resolve-RepoPath $file $paths)) }
    $leftBehind = @(foreach ($source in $oldSourcePaths.Values) {
            $null, $layer, $file = $source -split '/', 3
            $place = Resolve-RepoPath $file $paths
            # A record without the layer never had the file anywhere.
            foreach ($past in $pastRecords.Values | Where-Object { $layer -in $_.Layers }) {
                $former = Resolve-RepoPath $file $past.Paths
                if ($places.Contains($former)) { continue }
                # With a file at the new place, the one at the old place is another file of this repo.
                if ($tracked.ContainsKey($former) -and !$tracked.ContainsKey($place) -and $former -notin $ownFiles) { "$($tracked[$former]) -> $place" }
                # A person moved their own file, so it stays their own. An entry added after the layer's file had moved is about another file.
                $ownIndex = $ownFiles.FindIndex([Predicate[string]] { param($own) $own -eq $former })
                if ($ownIndex -ge 0 -and $former -in $past.OwnFiles -and !$tracked.ContainsKey($former) -and $tracked.ContainsKey($place)) { $ownFiles[$ownIndex] = $tracked[$place] }
            }
        })
    if ($leftBehind) {
        $list = ($leftBehind | Sort-Object -Unique | Select-Object -First 10) -join "`n"
        Stop-WithMessage "'paths' in $recordFile no longer matches where these files are. Move each with 'git mv', delete it, or list it under ownFiles if it is another file of yours. Or take back your change of 'paths' and use -Move:`n$list"
    }
}

# What -Move has to move, from where it is now to where it goes. Each file of a layer goes where the new paths put it.
$moves = [ordered]@{}
$layerPlaces = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
if ($asked) {
    foreach ($file in $formerFiles) {
        $current = Resolve-RepoPath $file $paths
        $target = Resolve-RepoPath $file $newPaths
        [void] $layerPlaces.Add($current)
        if ($current -cne $target) { $moves[$current] = $target }
    }
}
# The other files in a folder go with it. A longer entry is handled first and keeps its files.
$knownFiles = @(@($tracked.Values) + @($ownFiles) | Where-Object { $_ -ne $recordFile } | Select-Object -Unique)
foreach ($layerPath in $asked | Sort-Object Length -Descending) {
    $current = Resolve-RepoPath $layerPath $paths
    $target = Resolve-RepoPath $layerPath $newPaths
    if ($current -ceq $target) { continue }
    $keptByOthers = @($paths.Keys | Where-Object { $_ -ne $layerPath } | ForEach-Object { Resolve-RepoPath $_ $paths } |
            Where-Object { $_ -ne $current -and (Test-InFolder $_ $current) })
    # A folder that the repo never took holds only its own files, which stay.
    $isTaken = [bool] ($formerFiles | Where-Object { Test-InFolder $_ $layerPath })
    foreach ($file in $knownFiles) {
        if (!$isTaken -or !(Test-InFolder $file $current) -or $moves.Contains($file) -or $layerPlaces.Contains($file)) { continue }
        if ($keptByOthers | Where-Object { Test-InFolder $file $_ }) { continue }
        $moves[$file] = $target + $file.Substring($current.Length)
    }

    # A folder of its own, so that moving it again never takes other files along.
    if (!($takenFiles | Where-Object { $_ -ne $layerPath -and (Test-InFolder $_ $layerPath) })) { continue }
    $leaving = @($moves.Keys | Where-Object { Test-InFolder $_ $current })
    $there = @($tracked.Values | Where-Object { $_ -ne $target -and (Test-InFolder $_ $target) -and $_ -notin $leaving })
    $others = @($there | Where-Object { !$newSourcePaths.ContainsKey($_) -and !$oldSourcePaths.ContainsKey($_) })
    if ($others -and (@($leaving | Where-Object { $tracked.ContainsKey($_) }) -or $others.Count -eq $there.Count)) {
        Stop-WithMessage "$target already has other files, such as $($others[0]). Give $layerPath a folder of its own."
    }
}
$destinations = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($file in @($moves.Keys)) {
    if (!$tracked.ContainsKey($file)) { continue }
    $destination = $moves[$file]
    $isBlocked = !$destinations.Add($destination) -or $tracked.ContainsKey($destination) -or (Test-Path -LiteralPath $destination)
    for ($folder = $destination; !$isBlocked -and $folder.Contains('/'); ) {
        $folder = $folder.Substring(0, $folder.LastIndexOf('/'))
        $isBlocked = Test-Path -LiteralPath $folder -PathType Leaf
    }
    if ($isBlocked) { Stop-WithMessage "Can't move $file to ${destination}: something is already there. Move or delete that first. Nothing was changed." }
}
# An entry that only says what would happen anyway is left out.
foreach ($layerPath in $asked) {
    $others = [Collections.Generic.Dictionary[string, string]]::new($newPaths, [StringComparer]::OrdinalIgnoreCase)
    if (!$others.Remove($layerPath)) { continue }
    if ((Resolve-RepoPath $layerPath $others) -ceq $newPaths[$layerPath]) { [void] $newPaths.Remove($layerPath) }
}

# Nothing was changed up to here.
$movedFiles = [Collections.Generic.List[string]]::new()
foreach ($file in @($moves.Keys)) {
    $destination = $moves[$file]
    $ownIndex = $ownFiles.FindIndex([Predicate[string]] { param($own) $own -eq $file })
    if ($ownIndex -ge 0) { $ownFiles[$ownIndex] = $destination }
    if (!$tracked.ContainsKey($file)) { continue }
    [void] [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName((Join-Path $PWD.ProviderPath $destination)))
    git mv -- $file $destination
    if ($LASTEXITCODE) { Stop-WithMessage "Git couldn't move $file to $destination. Undo this run with 'git reset --hard'." }
    [void] $tracked.Remove($file)
    $tracked[$destination] = $destination
    $movedFiles.Add("$file -> $destination")
    # Git leaves the emptied folders. This deletes only an empty one, and a folder that stays is no reason to stop.
    for ($folder = $file; $folder.Contains('/'); ) {
        $folder = $folder.Substring(0, $folder.LastIndexOf('/'))
        try { [IO.Directory]::Delete((Join-Path $PWD.ProviderPath $folder)) }
        catch { break }
    }
}
# The files come from a hashtable, in another order on each run.
$movedFiles.Sort([StringComparer]::Ordinal)

$oldTree = New-LayerTree $record.commit $oldLayers $tracked $newPaths
$newTree = New-LayerTree $new $presentLayers $tracked $newPaths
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

foreach ($entry in $goneEntries) {
    $forAPerson.Add("$recordFile  (the layers no longer have '$entry', so its entry in 'paths' is gone. If they renamed it, -Move the new path)")
    [void] $newPaths.Remove($entry)
}

# Without an import, the checks in a layer's MSBuild part are off and nothing else says so.
$msbuildFiles = @(git -c core.quotePath=false ls-files -- '*.props' '*.targets' '*proj' | Select-Object -Unique)
$imports = @($msbuildFiles | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | ForEach-Object { (Get-Content -LiteralPath $_ -Raw) -replace '(?s)<!--.*?-->' }) -join "`n"
$parts = [ordered]@{}
foreach ($part in @(git -c core.quotePath=false ls-files -- 'eng/*.layer.props' 'eng/*.layer.targets' | Select-Object -Unique)) { $parts[$part] = $part }
# Also the ones that 'paths' keeps somewhere else.
foreach ($repoPath in $newSourcePaths.Keys) {
    $layerPath = $newSourcePaths[$repoPath] -replace '^layers/[^/]+/'
    if ($layerPath -ne $repoPath -and $layerPath -match '^eng/[^/]+\.layer\.(props|targets)$' -and (Test-Path -LiteralPath $repoPath)) { $parts[$repoPath] = $layerPath }
}
foreach ($part in @($parts.Keys)) {
    $layerName, $null, $kind = (Split-Path $parts[$part] -Leaf).Split('.')
    $pattern = "(\*|$([regex]::Escape($layerName)))\.layer\.$kind"
    $import = "eng/*.layer.$kind"
    if ($part -ne $parts[$part]) {
        # A wildcard reaches a moved part only when it names its folder.
        $pattern = "($([regex]::Escape((Split-Path $part -Leaf)))|$([regex]::Escape((Split-Path (Split-Path "./$part") -Leaf)))[\\/]\*\.layer\.$kind)"
        $import = $part
    }
    if ($imports -notmatch "<Import\s[^>]*$pattern") {
        $forAPerson.Add("$part  (nothing imports it, so it does nothing. Import $import in your Directory.Build.$kind, add the 'dotnet' layer if this repo doesn't have it, or delete the file)")
    }
}

New-Item -ItemType Directory -Force (Split-Path $recordFile) | Out-Null
$newRecord = [ordered]@{ commit = $new; layers = @($allLayers); ownFiles = @($ownFiles) }
if ($newPaths.Count) {
    $newRecord.paths = [ordered]@{}
    # Ordinal, so that every computer writes the same record. Sort-Object sorts by its culture.
    $entries = [string[]] $newPaths.Keys
    [Array]::Sort($entries, [StringComparer]::Ordinal)
    foreach ($entry in $entries) { $newRecord.paths[$entry] = $newPaths[$entry] }
}
$recordJson = $newRecord | ConvertTo-Json
Set-Content -LiteralPath $recordFile ($recordJson.ReplaceLineEndings("`n") + "`n") -NoNewline
# With core.safecrlf git refuses the file, and the next update needs it in the commit.
git -c core.safecrlf=false add -f -- $recordFile
if ($LASTEXITCODE) { $forAPerson.Add("$recordFile  (couldn't be staged. When other files are listed as not applied, undo this run with 'git reset --hard' and try again. Otherwise 'git add' it)") }

$sinceLastUpdate = [Collections.Generic.List[string]]::new()
if ($record.commit) {
    $layerFolders = @($allLayers | ForEach-Object { "layers/$_" })
    foreach ($line in @(git log --no-show-signature --abbrev=12 --format='%h %s' "$($record.commit)..$new" -- $layerFolders)) {
        $sinceLastUpdate.Add($line)
    }
}

"From $Ref at $($new.Substring(0, 12)) ($(git show --no-patch --no-show-signature --format=%cs $new))"
"Layers: $($allLayers -join ', ')"
Write-Group 'Changes to these layers since the last update' $sinceLastUpdate
Write-Group 'Moved' $movedFiles
Write-Group 'Added' $added
Write-Group 'Changed' $changed
Write-Group 'Removed' $removed
Write-Group 'Skipped' $skipped
Write-Group 'Your own files that changed in the best practices repo. They were left alone' $ownChanged
Write-Group 'A person must look at these before the commit' $forAPerson
''
if ($forAPerson.Count) { exit 1 }
if ($movedFiles.Count -or $added.Count -or $changed.Count -or $removed.Count) { "The changes are staged. Review them with 'git diff --cached', then commit." }
elseif (git status --porcelain) { "No file changes. Commit $recordFile." }
else { 'Already up to date.' }
exit 0
