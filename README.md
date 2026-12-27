# hardware-toolchains

Docker images with the design tools for my hardware projects. They replace the copies of the same Dockerfiles in each project, so a tool is updated in one place and every project builds with exactly the same version.

| Image | Contains |
| --- | --- |
| [`valentas/hardware-eda`](https://hub.docker.com/r/valentas/hardware-eda) | KiCad 10 with symbols, footprints and 3D models, SKiDL, kinet2pcb, ngspice, OR-Tools, fastroute, JLC2KiCadLib, shapely, matplotlib, pytest |
| [`valentas/hardware-cad`](https://hub.docker.com/r/valentas/hardware-cad) | CadQuery, OpenCascade, VTK (renders without a display), trimesh, scipy, matplotlib, rsvg-convert, pytest |
| [`valentas/hardware-firmware`](https://hub.docker.com/r/valentas/hardware-firmware) | PlatformIO, g++ with address and undefined-behaviour sanitizers, clang-format 19, clang-tidy 19 |

All images run natively on Intel/AMD (`linux/amd64`) and Apple Silicon or other ARM (`linux/arm64`).

## Use in a project

```yaml
services:
  eda:
    image: valentas/hardware-eda:2026.12.27.2100@sha256:<digest>
    volumes: [".:/work"]

  cad:
    image: valentas/hardware-cad:2026.12.27.2100@sha256:<digest>
    volumes: [".:/work"]

  firmware:
    image: valentas/hardware-firmware:2026.12.27.2100@sha256:<digest>
    volumes: [".:/work", "platformio:/opt/platformio"]

  lint: # the official image is enough for Python linting
    image: ghcr.io/astral-sh/ruff:0.17.0
    volumes: [".:/work"]
    working_dir: /work

volumes:
  platformio: # keeps downloaded compilers between runs
```

```bash
docker compose run --rm -T eda "python3 -m pytest -q hardware/tests"
```

Pin the tag **and** the digest. The publish job prints the exact line for each image.

What every image guarantees:

- The project is mounted at `/work`. A command is one string, run by `bash -c`.
- `python3` is Python 3.13 with all listed packages.
- It runs as root by default. With `--user "$(id -u):$(id -g)"` files get your own user on Linux.
- KiCad finds the project's own footprints as `gateway_fp` in `/work/hardware/circuits/lib/gateway_fp.pretty`.

## Tags

| Tag | Meaning |
| --- | --- |
| `2026.12.27.2100` | One build: year, month, day, hour and minute in UTC. It never moves. Use this. |
| `latest` | The newest build; moves |

All three images of one build have the same tag. The image label `org.opencontainers.image.revision` names the commit it was built from.

## Build and test locally

```bash
docker buildx bake                                # all images, or: docker buildx bake cad
tests/run.sh cad valentas/hardware-cad:dev
```

The tests use the tools as projects do. For example, the eda test turns a SKiDL circuit into a board, routes it with fastroute, runs DRC, and exports Gerbers, STEP and a render.

## Updating

The [Updates workflow](.github/workflows/updates.yml) compares every pinned tool with its newest release each week and keeps one issue listing them. To see the list now, run `python3 scripts/updates.py`.

| What | How |
| --- | --- |
| Python package | Change it in `requirements/*.in`, then run `scripts/lock.sh`. `scripts/lock.sh --upgrade` also refreshes indirect packages. |
| KiCad or any Debian package | Set `DEBIAN_SNAPSHOT` to a [newer snapshot](https://snapshot.debian.org/archive/debian/), and the three `KICAD_*_VERSION` values to what it contains. Refresh the base image digest at the same time. |
| fastroute | Set the version and both checksums from its `SHA256SUMS.txt`. |
| Workflow actions | Dependabot opens a pull request each month. |

Python packages younger than 7 days are skipped, so that a hijacked release has time to be noticed.

Before releasing newer tools, run the test suites of the projects with the locally built `:dev` images.

## Releasing

Every merge to `main` builds, tests and publishes all three images. Pull requests are built and tested, not published. To rebuild without a change, run the Images workflow by hand on `main`.

Images are published only after all of them passed their tests on both architectures. Each comes with a software bill of materials and build provenance.

The repository needs two secrets: `DOCKERHUB_USERNAME`, and `DOCKERHUB_TOKEN`, a Docker Hub access token with read and write permission.

## What does not belong here

Tools that one project uses stay in that project: the ARM compiler in CellBridge, the KNX product and lab images, and the FPGA, app and router-comparison images in Open Live Sonar.

## License

[MIT](LICENSE) for the files in this repository. The tools inside the images keep their own licenses.
