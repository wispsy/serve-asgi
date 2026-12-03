# Pretty Notebook ASGI staging qualification

This profile qualifies an installed application on private local sockets. It does not publish packages, change an existing application checkout, configure a host service or deploy a site. Source and artifact identities are retained in the qualification report and owning issue/PR.

## Pinned application inventory

The selected source is `wispsy/prettynb` revision `1661b61229f4347e4aee3f62bedcf12c80443654`, package version 0.13.0. `apps/web/main.py:create_app` constructs `ExposedApplication` over Expose API 0.2.0. Tortoise/aiosqlite, application-owned SQLite and immutable publication blobs own persistence. `site.lock` coordinates writers on one host. Public search/navigation snapshots refresh from committed catalog revision signatures. Authentication, grants, token revocation, multipart limits and application error policy remain owned by Pretty Notebook.

The application exposes HTTP publication, search, forms, image/file delivery and administration. It has no registered SSE or WebSocket application routes at this revision. The server's independent HTTP streaming/WebSocket suites continue to cover those protocols; this receipt does not invent application features. The application supports a 16 MiB body limit, so the staging server config explicitly matches it instead of inheriting the development server's 1 MiB default.

The production dependency locks in `apps/web/` remain authoritative. Preparation archives that exact Git revision, builds its wheel and installs the wheel into isolated environments. The candidate retains all exact dependency versions/hashes except the optional Gunicorn/Uvicorn/Uvicorn-worker/uvloop server packages. The rollback environment retains the complete original lock. Both use the qualified Backpack Store lock. Package imports are verified to come from site-packages, and the candidate refuses an environment containing prior servers, FastAPI or Starlette. Base serve-asgi runtime dependencies stay empty.

## Reproduce

```sh
uv build --wheel --out-dir /tmp/asgi-artifacts
python scripts/prepare_prettynb.py --source /path/to/prettynb --directory /tmp/prettynb-profile --serving-wheel /tmp/asgi-artifacts/serve_asgi-1.0.0-py3-none-any.whl
python scripts/build_ingress.py /tmp/qualification-ingress
python scripts/qualify_prettynb.py --manifest /tmp/prettynb-profile/manifest.json --nginx /tmp/qualification-ingress/nginx-1.30.8/objs/nginx --output reports/prettynb.json
```

Use fresh private output directories and CPython 3.14. Preparation never installs into the application's or caller's active environment. The optional `--extra-wheel` seam is for explicitly selected paired-package qualification, not an implicit application dependency. The ingress tool builds official nginx 1.30.8 source with SHA-256 `f867314ada32e717b949930859656c48a72dc6657aec598db58af2f98a40e1c1`; there is no system installation or daemon registration. Only HTTP/1.1 proxying is compiled for this fixture. The [official download](https://nginx.org/en/download.html) and [advisory](https://nginx.org/en/security_advisories.html) pages own upstream release/security information.

The real HTTP profile verifies bootstrap/login and identity, refused authentication/hosts, validation errors, conditional publication/conflicts, an upload larger than 1 MiB, full/HEAD/range downloads, contact/inbox persistence and authenticated inventory. It restarts an inherited TCP listener, stops the candidate, reopens the same fixture state on the pinned Gunicorn/Uvicorn stack, then returns to the candidate. A second profile sends actual application requests through nginx into a private 0600 Unix socket; it verifies proxy headers are overwritten, restart works and socket paths are removed safely. Fixture credentials stay in memory/private process environments; reports exclude tokens, request bodies and private application logs.

`.github/workflows/application.yaml` repeats the installed profile on Linux/macOS and retains a sanitized JSON receipt with application revision, wheel digests, input lock digests, nginx source identity and check names. Ordinary library tests and installed wheel/source checks remain in CI. Re-run the application profile when serving behavior or this fixture changes.

## Staging deployment and rollback plan

1. Build the selected serving artifacts and the pinned application wheel; retain their SHA-256 digests plus the application source/lock identities. Prepare a candidate environment separately from the existing deployment environment.
2. Obtain a complete stopped-site application backup: SQLite plus sidecars as required by the application's procedure, pages/blobs, images, settings, credentials and environment. Restore into a new private staging data root. Use staging-only secrets and a protected Unix parent directory. Never qualify against a running production data directory.
3. Configure a loopback/inherited or private Unix listener with the 16 MiB request cap, explicit deadlines and explicit ingress trust. Bind nginx only to the staging endpoint. Production TLS/certificate policy stays with the existing ingress owner; the local HTTP ingress receipt does not qualify public HTTPS operations.
4. Run the retained authentication, publication, upload/download and restart checks through ingress. RUN-07 adds the pinned multi-worker supervision/messaging topology; this single-server receipt does not replace that gate.
5. Stop and drain the candidate before selecting the old environment. For the same application revision, the existing Gunicorn/Uvicorn profile can reopen its complete stopped state, as rehearsed here. For an application/schema rollback, restore its matching complete backup into a new root following Pretty Notebook's own recovery procedure. Do not mix application versions or partial backups.
6. Record staging source/artifact identities, checks and rollback results in the owning issue. Public staging exposure, production deployment and package publication remain explicit operator actions with separate authorization.
