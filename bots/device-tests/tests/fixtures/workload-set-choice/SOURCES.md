# Fixture sources (workload-set-choice)

Downloaded 2026-12-18 from NuGet (https://api.nuget.org).

| Fixture | Source | What was kept |
|---|---|---|
| `net10-sets.tsv` | The `microsoft.net.workloads.<band>` packages of bands 10.0.100 and 10.0.400 (the iOS and Mac Catalyst manifest of every set, from `data/microsoft.net.workloads.workloadset.json`), each manifest package (`xcode.recommendedVersion` from `data/WorkloadDependencies.json`) and the NuGet registration5-gz-semver2 index (publish time) | One row per set, 41 in all: set version (the package version converted as `workload_set_version` does), band, publish time in UTC, listed flag, the iOS and Mac Catalyst Xcode. Sorted by publish time. |

Used by the replay in `test_workload_set_choice.py`. Bands 10.0.200 and 10.0.300 are not in the table: no manifest data was downloaded for them.
