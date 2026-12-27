# Working on this repository

Read `README.md` first; it explains the images, tags and update steps.

- One `Dockerfile`, one stage per image, all on the same pinned `base`. Do not add per-project images or project-specific tools; see "What does not belong here".
- Everything is pinned: the base image by digest, Debian by snapshot, Python by hashed lock files, downloads by SHA-256, workflow actions by commit. Never add an unpinned download.
- `requirements/*.txt` are generated. Edit `*.in` and run `scripts/lock.sh`.
- A tool that projects rely on needs a test in `tests/` that uses it for real work, not only `--version`.
- `/work`, `/home/tool`, `/opt/venv`, `/opt/platformio`, the `bash -c` entrypoint and the `gateway_fp` library are used by projects. Changing one is a major version.
- Run before pushing: `docker buildx bake`, then `tests/run.sh <image> valentas/hardware-<image>:dev` for each image, on the changed images at least.
- Pushing to `main` publishes `edge`; pushing a `v*` tag publishes a release. Do neither without the owner's approval.
