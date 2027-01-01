## What and why

<!-- One behaviour or fix. What changes for a user or contributor, and why. -->

## How it was verified

<!-- Commands you ran and what you saw. Say plainly what you did NOT verify
     (for example: a real device, a Docker build, a systemd host). -->

## Checklist

- [ ] Tests were written first and seen to fail for the right reason
- [ ] `pytest` and `ruff check .` pass locally
- [ ] `npm test` passes (if the web UI changed)
- [ ] Firmware checks pass (if `firmware/` changed): `cargo test --workspace`, `cargo clippy`, `cargo fmt --check`
- [ ] Shell scripts changed are `bash -n` and `shellcheck` clean, with a case in `tests/test_ops_files.py`
- [ ] Docs, `.env.example` and `CHANGELOG.md` ("Unreleased") match the change
- [ ] No data crosses a new boundary (endpoint, upload, telemetry) — or the justification is above and the README's list of outbound connections is updated
- [ ] No secrets, hostnames or personal infrastructure in the diff
