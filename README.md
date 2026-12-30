# hardware-toolchains

Docker images with the design tools for my hardware projects. They replace the copies of the same Dockerfiles in each project, so a tool is updated in one place and every project builds with exactly the same version.

| Image | Contains |
| --- | --- |
| [`valentas/hardware-eda`](https://hub.docker.com/r/valentas/hardware-eda) | KiCad 10 with symbols, footprints and 3D models, SKiDL, kinet2pcb, ngspice, KiCadRoutingTools (placer), fastroute (router), the `board` command, JLC2KiCadLib, OR-Tools, shapely, matplotlib, pytest |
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

## Place a board

`place-board` runs the placer of [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) with the board's own rules:

```bash
place-board board.kicad_pcb out/ --plan layout_main.yaml --parts parts.json   # 12 placements, the best 6 listed in out/candidates.json
place-board apply out/s10.kicad_pcb board.kicad_pcb                           # move the parts there and remove all tracks
```

- The board must already hold every part and the outline, with the fixed parts locked.
- `placement.close` holds the distances from the datasheets (`{part: C11, to: U3, max: 1.5}`, mm between the pads that share a net), `placement.sketches` the datasheet layouts of converters.
- The plan must list every reserved area: posts, clips, antennas, labels. Without a `keepouts` list the command stops, because the placer would otherwise fill those areas.
- Route every listed placement and keep the best. The placer's own cost does not show whether a board can be routed.

`place-board --help` lists all plan fields.

## Circuits, checks and releases

`board` holds the scripts that were copied between the projects. It runs anywhere inside a project, in the eda image. The cad image has `boardkit.project` for reading the spec.

The main commands:

```bash
board circuits            # netlists and parts lists from the SKiDL sources
board components          # part positions, sizes and heights for the CAD side
board jlc check           # every part against JLCPCB's data: value, pins, placement
board photo               # raytraced pictures of the finished boards, for READMEs
board release             # Gerbers, ODB++, JLCPCB files, drawings, models, panel and parts orders
```

`board help` lists the rest. It expects this layout:

| Path in the project | Content |
| --- | --- |
| `hardware/product/spec.yaml` | Variants and their `boards`, `accessory_boards` (not on the panel) and `legacy_boards` (released, never ordered) |
| `hardware/circuits/variants/<variant>/<board>.py` | The circuit: `build()` and `NET_CLASSES` |
| `hardware/circuits/variants/<variant>/layout_<board>.yaml` | Board frame and part heights |
| `hardware/circuits/project.py` | What only this project knows: passives, off-board parts, extra release steps |
| `hardware/layout/<variant>/<board>/<board>.kicad_pcb` | The stored layout |
| `hardware/product/jlc_reference.json` | JLCPCB's data for every part, written by `board jlc snapshot` |

Settings go under `tooling:` in `spec.yaml`. The text at the top of each file in [`boardkit/`](boardkit) describes its settings; `boardkit/project.py` describes the hooks. Python code imports the same functions with `from boardkit import release`.

- `JLC_LIVE=0` checks against the stored JLCPCB data, without the network and without stock. Use it in CI.
- A part that could not be checked is printed as `NOT CHECKED`.
- Placing, routing and cleaning up tracks is still each project's own `layout.py`.

## Pictures of boards

| For | Use | Image |
| --- | --- | --- |
| A board in a README or guide | `board photo --out docs/images` | eda |
| The enclosure with its real boards inside | `boardkit.board_model`: a board's STEP file as VTK actors | cad |
| A part that KiCad has no 3D model for | `boardkit.part_models`: ready models such as the XIAO ESP32C6, and the colours and helpers for new ones | cad |

`board photo` lists every part without a 3D model, because KiCad leaves it out of the picture without a word.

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

The tests use the tools as projects do. For example, the eda test turns a SKiDL circuit into a board, routes it with fastroute, runs DRC, and exports Gerbers, STEP and a render. A second one releases a small project of two boards with `board`.

## Updating

The [Updates workflow](.github/workflows/updates.yml) compares every pinned tool with its newest release each week and keeps one issue listing them. To see the list now, run `python3 scripts/updates.py`.

| What | How |
| --- | --- |
| Python package | Change it in `requirements/*.in`, then run `scripts/lock.sh`. `scripts/lock.sh --upgrade` also refreshes indirect packages. |
| KiCad or any Debian package | Set `DEBIAN_SNAPSHOT` to a [newer snapshot](https://snapshot.debian.org/archive/debian/), and the three `KICAD_*_VERSION` values to what it contains. Refresh the base image digest at the same time. |
| fastroute | Set the version and both checksums from its `SHA256SUMS.txt`. |
| KiCadRoutingTools | Set the version and the commit its tag points to. Then place and route a few project boards and compare: a new version changes every placement. |
| Workflow actions | Dependabot opens a pull request each month. |

Python packages younger than 7 days are skipped, so that a hijacked release has time to be noticed.

Before releasing newer tools, run the test suites of the projects with the locally built `:dev` images.

## Releasing

Every merge to `main` builds, tests and publishes all three images. Pull requests are built and tested, not published. To rebuild without a change, run the Images workflow by hand on `main`.

Images are published only after all of them passed their tests on both architectures. Each comes with a software bill of materials and build provenance.

The repository needs two secrets: `DOCKERHUB_USERNAME`, and `DOCKERHUB_TOKEN`, a Docker Hub access token with read and write permission.

## Changing `boardkit`

Projects pin an image, so a change reaches a board only when its project takes a newer image. Before merging, release the projects with the `:dev` image and compare the JLCPCB files, Gerbers and panel with the committed release. Facts about one product belong in that project's `project.py` or `spec.yaml`.

## What does not belong here

Tools that one project uses stay in that project: the ARM compiler in CellBridge, the KNX product and lab images, and the FPGA, app and router-comparison images in Open Live Sonar.

## License

[MIT](LICENSE) for the files in this repository. The tools inside the images keep their own licenses.
