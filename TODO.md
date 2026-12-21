# TODO

## Windows code signing and publisher verification

> [!NOTE]
> Currently on hold: the SignPath Foundation application was declined, so
> public Windows code signing is deferred for now. The checklist below is kept
> for reference if a commercial certificate or Azure Artifact Signing is
> revisited later.

- [ ] (On hold) Choose a trusted code-signing provider and publisher identity:
  - ~~[SignPath Foundation](https://signpath.org/)~~ (declined).
  - A commercial code-signing certificate with a verified publisher identity.
  - [Azure Artifact Signing](https://learn.microsoft.com/en-us/azure/artifact-signing/),
    subject to identity and regional eligibility.
- [ ] (On hold) Complete the provider's verification and approval process.
- [ ] (On hold) Integrate Authenticode signing into the release pipeline:
  - Sign `bin/rvm.exe` before creating the ZIP and setup.
  - Sign the uninstaller during NSIS compilation using `!uninstfinalize`.
  - Sign the final setup executable.
  - Build the npm tarball only after signing setup, so it bundles the signed
    setup; verify the bundled setup's signature and hash against the setup from
    the same build. Different stable and develop builds need separate checks.
  - Use SHA-256 and an RFC 3161 timestamp.
  - Keep credentials outside the repository and use a consistent signing identity.
- [ ] (On hold) Verify signatures and publisher names before uploading release assets or
  publishing the npm tarball.
- [ ] (On hold) Test downloaded releases and npm installation on a clean Windows system,
  including SmartScreen and Defender behavior.

Publisher/version metadata is already included in setup, but does not replace a
trusted signature. Signing identifies the publisher; SmartScreen reputation must
still accumulate, and even EV certificates do not guarantee immediate trust.
Self-signed certificates are not suitable for general public distribution.

Reference: [Microsoft code-signing options](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options).

## Native npm migration and remaining acceptance

The native bridge has been published under the existing npm package as
`develop`, and migration from 1.0.8 has been exercised. GitHub releases use the
original repository. The checks below
track remaining coverage and ongoing compatibility, not a prerequisite for the
already completed develop publication.

- [ ] In a disposable Windows VM, migrate an actual 1.0.8 installation via
  setup, npm update, and the old `rvm get`; repeat in CMD and PowerShell.
- [ ] Verify original configuration bytes/extension fields, active sessions,
  installed Ruby files, custom data directories and long PATH values survive.
- [ ] Check deferred cleanup with active legacy/npm processes, restricted
  permissions, interrupted setup and subsequent retry/rollback.
- [x] Publish the native bridge under the existing `rvm-windows` package name on
  the opt-in `develop` channel; npm script-approval policies may require opt-in.
- [x] Consolidate the native implementation in the original repository while
  preserving history and existing version tags.
- [ ] Retire the migration class and legacy updater fixtures only after old
  installations no longer need support; do not remove the ongoing npm bridge.

## WinGet distribution

- [ ] Fork `microsoft/winget-pkgs` under `magynhard`.
- [ ] Create a classic GitHub PAT with `public_repo` scope and save it as the
  repository secret `WINGET_TOKEN`.
- [ ] Submit the initial `1.1.6` manifest PR (`magynhard.rvm-windows`) to
  `microsoft/winget-pkgs`.
- [ ] After the PR is merged, add the WinGet installation option
  (`winget install magynhard.rvm-windows`) to `README.md`.
