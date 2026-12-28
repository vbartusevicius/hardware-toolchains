# Working on this repository

Read `README.md` first; it explains the images, tags and update steps.

- One `Dockerfile`, one stage per image, all on the same pinned `base`. Do not add per-project images or project-specific tools; see "What does not belong here".
- Everything is pinned: the base image by digest, Debian by snapshot, Python by hashed lock files, downloads by SHA-256, git sources by commit, workflow actions by commit. Never add an unpinned download.
- `boardkit/` holds no facts about one product. Never report something unchecked as passed, and never let a KiCad export count as done without looking at its result: run commands with `project.run`, because parallel exports overwrite each other in a shared `/tmp`.
- `requirements/*.txt` are generated. Edit `*.in` and run `scripts/lock.sh`.
- A tool that projects rely on needs a test in `tests/` that uses it for real work, not only `--version`.
- `/work`, `/home/tool`, `/opt/venv`, `/opt/platformio`, `place-board`, `board` with its files and spec keys, the `bash -c` entrypoint and the `gateway_fp` library are used by projects. Changing one breaks them: say so in the commit message and plan the change in each project.
- Run before pushing: `docker run --rm -v "$PWD:/r:ro" -w /r ghcr.io/hadolint/hadolint:v2.15.1 hadolint Dockerfile` (the version CI uses; others report different things), `docker buildx bake`, then `tests/run.sh <image> valentas/hardware-<image>:dev` for each image, on the changed images at least.
- Every push to `main` publishes images to Docker Hub. Work on a branch, and merge only with the owner's approval.
