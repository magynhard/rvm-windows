# TODO

## WinGet distribution

The `magynhard/winget-pkgs` fork, `WINGET_TOKEN` secret, and validated initial
`1.1.6` manifest PR
[microsoft/winget-pkgs#513420](https://github.com/microsoft/winget-pkgs/pull/513420)
(CLA signed, `Azure-Pipeline-Passed`, `Validation-Completed`) are in place.

- [ ] Wait for moderator approval and merge of
  [microsoft/winget-pkgs#513420](https://github.com/microsoft/winget-pkgs/pull/513420)
  (if a newer stable release ships before merge, update that existing PR
  instead of opening a second one).
- [ ] After the PR is merged, document `winget install magynhard.rvm-windows` in
  `README.md` and verify `.github/workflows/winget.yml` on the next stable
  release.

## Legacy 1.0.x migration and maintenance

The native Crystal implementation has been consolidated in this repository and
published as the default `latest` npm package starting with `1.1.6` (with
`develop` retained for opt-in prereleases).

- [ ] Later: retire `LegacyInstallationMigration` and legacy updater fixtures
  once `1.0.x` installations no longer need migration support (do not remove
  the ongoing npm bridge).
