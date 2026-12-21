# Host Development Image

Docker image for building, testing and QA-checking C++ projects **on the machine
that runs them** — no cross-compiler, no target hardware. Ubuntu with GCC, clang,
CMake and Ninja, plus the linters and analyzers a CI pipeline runs beside a build —
and Node.js with corepack, for a web frontend that lives in the same tree. It
carries a toolchain and nothing to link beyond the standard library: a project
brings its test framework and its third-party code at its own pins.

## Overview

A static analyzer reads the *host's* standard library, not the project's, so
`clang-tidy` means one thing under libc++ (macOS) and another under libstdc++
(Linux, and every CI runner): the same pinned analyzer reports findings on one and
stays silent on the other. This image is the Linux answer, reproducible on any
machine — a developer gets the CI verdict locally, on their own architecture,
without waiting for a pull-request run to tell them.

Everything it installs by name is pinned: the Python tools with `==`, and the
Node.js, `lychee` and `docker` releases to a per-architecture SHA-256. pnpm is
left out by design — the project pins it, not the image (see
[Frontend](#frontend)). The versions are recorded as image labels, so a consumer
can assert the image agrees with its own pins instead of assuming it (see
[Verifying the pins](#verifying-the-pins)).

## What's Inside

**Base Environment:**
- Ubuntu (the release the tag names), matching the CI runner image
- Python 3 from the distribution, with the QA tools in a virtualenv at
  `/opt/qa-venv` that is first on `PATH`

**Build Tools:**
- build-essential (gcc, g++, make) — the default compiler. GCC's sanitizer
  runtimes (`libasan`, `libubsan`, `libtsan`) come with it, so `-fsanitize=…`
  builds need nothing extra
- clang from the Ubuntu archive, with its own sanitizer runtime (compiler-rt) and
  `llvm-symbolizer` — reached by its versioned name only (`clang++-<version>`,
  the version in the `dev.jethome.clang.version` label), for a second ASan build
  that catches what GCC's misses (see [Sanitizer Builds](#sanitizer-builds)). It
  links the same libstdc++ as GCC
- cmake, ninja-build, pkg-config
- ccache, wired into CMake builds through `CMAKE_{C,CXX}_COMPILER_LAUNCHER`, with
  its cache at `/opt/ccache`

**QA Tools:**
- clang-format, clang-tidy — same LLVM line, both pinned
- ruff, mypy, pytest with pytest-xdist, jsonschema
- segno and zxing-cpp — an independent QR encoder and decoder, for checking a
  project's own QR code against both; zxing-cpp comes as a prebuilt wheel on both
  platforms and reads a `memoryview` of grayscale pixels, so neither numpy nor
  Pillow is needed (and neither is in the image)
- paho-mqtt — the Python MQTT client (API 2.x). Not to be confused with the C
  library paho.mqtt.c, which this image does not carry
- lychee — offline markdown link checker
- the Docker **client** — for starting sibling containers through a mounted
  daemon socket; there is no daemon in this image (see
  [Starting sibling containers](#starting-sibling-containers))
- git, curl, jq

**Frontend:**
- Node.js, an LTS release from Node's own tarball, in `/usr/local` — `node`,
  `npm`, `npx` and `corepack` by bare name; the version is in the
  `dev.jethome.node.version` label
- corepack enabled: `pnpm` and `yarn` are its shims, and each runs the version the
  project's `packageManager` field names (see [Frontend](#frontend)). Yarn Berry
  then hands over to a `yarnPath` in the project's `.yarnrc.yml` where one is set,
  a file the checkout itself supplies

## Quick Start

### Available Tags

| Tag Type | Example | Usage |
|----------|---------|-------|
| **Latest** | `latest` | Always points to newest build (floating) |
| **Version** | `ubuntu-<version>` | Newest build on that Ubuntu base. Moves on every rebuild |
| **Commit** | `sha-<short-commit>` | The newest build of that commit, under the name every image of this repo shares — rewritten if the commit is rebuilt |
| **Revision** | `ubuntu-<version>-r<run-id>.<attempt>` | One build. Never moves, never reused |
| **Version + commit** | `ubuntu-<version>-sha-<short-commit>` | The **latest** build of that commit — rewritten if the commit is rebuilt |

**Tag Recommendations:**
- **Development**: `latest` for convenience
- **CI/CD**: the version tag to track the newest build of an Ubuntu base, or a
  revision tag to stay on exactly one. The version tag is not a reproducible pin —
  it is rewritten on every rebuild
- **Rolling back**: use `ubuntu-<version>-r<run-id>.<attempt>`. It names one build
  and is never reused, while `ubuntu-<version>-sha-<short-commit>` names the newest
  build of a commit and moves when that commit is rebuilt. The version tag itself is
  rewritten on every rebuild

No name here is guaranteed to exist forever: the registry enforces no immutability,
and roughly nine months of versions have been removed by hand before. The revision
tag is the name to pin, and the digest (`…@sha256:<digest>`) is the only identity
that cannot change at all.

### Pull Image

```bash
# Latest build
docker pull ghcr.io/jethome-iot/jethome-dev-host:latest

# A specific Ubuntu base - its newest build
docker pull ghcr.io/jethome-iot/jethome-dev-host:ubuntu-<version>
```

### Build a Project

```bash
docker run --rm \
  -u $(id -u):$(id -g) \
  -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  bash -c 'cmake -S . -B build -G Ninja && cmake --build build'
```

### Run Tests

```bash
docker run --rm \
  -u $(id -u):$(id -g) \
  -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  ctest --test-dir build --output-on-failure
```

### Run the Analyzers

```bash
# Formatting, over the files git knows about
docker run --rm -u $(id -u):$(id -g) -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  bash -c 'git ls-files "*.cpp" "*.h" | xargs clang-format --dry-run --Werror'

# Static analysis, against the compile database the build above produced. The
# image sets CMAKE_EXPORT_COMPILE_COMMANDS=ON, so an ordinary `cmake -S . -B build`
# writes build/compile_commands.json and `-p build` resolves without a second flag.
# The check set comes from the project's own .clang-tidy; with no such file
# clang-tidy has nothing enabled and exits non-zero, so name the checks instead
docker run --rm -u $(id -u):$(id -g) -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  clang-tidy -p build src/main.cpp                      # project with .clang-tidy

docker run --rm -u $(id -u):$(id -g) -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  clang-tidy '--checks=-*,bugprone-*' -p build src/main.cpp   # project without one

# Markdown links. `--offline` skips the network and checks that relative links
# resolve to files on disk; `--include-fragments` adds the #anchor check, which is
# off by default. A project with a lychee.toml of its own needs neither flag
docker run --rm -u $(id -u):$(id -g) -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  lychee --offline --include-fragments '**/*.md'
```

### Frontend

corepack is enabled and no pnpm is baked in: the `pnpm` on `PATH` is corepack's
shim, which runs the version the project's `package.json` names in
`packageManager`, checking the hash that field carries when it downloads that
version. So the project, not the image, decides which pnpm runs, and a bump there
needs no new image.

```bash
docker run --rm -u $(id -u):$(id -g) -v "$(pwd)":/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  bash -c 'cd frontend && pnpm install --frozen-lockfile && pnpm run build'
```

The first `pnpm` in a container downloads that version from the npm registry, so
it needs the network. It lands in corepack's cache under `$HOME`, which lives and
dies with the container, so every `docker run --rm` fetches it again — and a
version already in that cache is not checked against a hash again.

The download prompt corepack would show in a terminal is off
(`COREPACK_ENABLE_DOWNLOAD_PROMPT=0`): what it would ask about is a release at the
version the project already chose, and in CI it never asks at all.

**A project's `.corepack.env` is not read** (`COREPACK_ENV_FILE=0`). corepack
would otherwise take every `COREPACK_*` setting in it, and those can point it at
code the checkout chose — a URL in `packageManager`, another registry with
signature checks off, or a `COREPACK_HOME` inside the checkout holding a "cached"
pnpm it ships itself. A setting the project genuinely needs, such as a registry
mirror, is passed with `-e`, which is a decision taken outside the checkout. None
of this makes an untrusted checkout safe to build: `pnpm install` and `pnpm run`
execute the project's own scripts.

### Interactive Shell

```bash
docker run -it --rm \
  -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest
```

## Running as the Invoking User

Pass `-u $(id -u):$(id -g)` and build output in `/workspace` belongs to you rather
than to root. The image is set up for it:

- `git config --system --add safe.directory '*'` — a mounted checkout is owned by
  a uid the image has no passwd entry for, and without this git refuses it as
  *dubious ownership*, taking `git ls-files` and `git describe` with it.
- `HOME=/home/build` — that uid has no home directory, and tools that write one
  would otherwise try `/`. It is a directory of the image's own rather than `/tmp`,
  which a caller is free to replace (`--tmpfs /tmp`, a volume over it, a cleanup
  step) and would take `HOME` with it mid-run.
- `CCACHE_DIR=/opt/ccache`, mode `1777` — mount a volume there to keep the cache
  between runs. Two things to know before sharing one:
  - **One uid per cache.** ccache creates its subdirectories with the creating
    user's ownership and umask, so a cache first written by one uid and then used
    by another fails with *failed to create temporary file … Permission denied*.
    Same uid, or `-e CCACHE_UMASK=000` from the start.
  - **One trust level per cache.** On a hit ccache returns the stored object file
    without re-deriving it, so a cache shared between untrusted (pull-request) and
    trusted (release) builds lets the first decide what the second links.

On Docker Desktop (macOS, Windows) ownership is mapped for you, so the flag
changes nothing; on Linux it is what keeps `build/` writable afterwards.

## Starting Sibling Containers

The image carries the Docker **client** and no daemon, so a test suite that stands
its own services up — a broker, a database — talks to the daemon of whoever runs
the image. The containers it starts are siblings of this one: they are the host's,
they do not stop when this container does, and a port they publish on `127.0.0.1`
is the *host's* loopback, not this container's.

Mount the socket:

```bash
docker run --rm \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  docker ps
```

**Mounting that socket is granting root on the host.** Anything that can talk to
the daemon can start a container with `--privileged` and the host's `/` mounted,
which is a complete takeover of the machine running the daemon — the container
boundary buys nothing here. Two consequences worth stating plainly:

- **Never mount it in a job that runs untrusted code.** A workflow triggered by
  `pull_request` from a fork runs the fork's code; a socket in that job hands the
  fork the runner. Keep it to jobs whose code is already trusted.
- **`--group-add` below is not a downgrade.** It restores exactly the access root
  had; the unprivileged uid is about file ownership in `/workspace`, not about the
  daemon.

**Permissions on that socket are yours to arrange, not the image's.** Running as
root — which is what a CI job `container:` does — the mounted socket just works.
Running as yourself it does not: the socket is `srw-rw----`, so an unprivileged
uid needs the group that owns it.

Take that gid from *inside* a container, not from the host. On Linux the two
agree (the host's `docker` group); on Docker Desktop they do not — the socket is
proxied into the VM and arrives owned by `0:0`, so a gid read on the Mac would be
the wrong number:

```bash
IMAGE=ghcr.io/jethome-iot/jethome-dev-host:latest
SOCK_GID=$(docker run --rm -v /var/run/docker.sock:/var/run/docker.sock "$IMAGE" \
             stat -c '%g' /var/run/docker.sock)

docker run --rm \
  -u $(id -u):$(id -g) \
  --group-add "$SOCK_GID" \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v $(pwd):/workspace \
  "$IMAGE" \
  docker ps
```

**Paths in a sibling's `-v` are resolved by the daemon, on the host.** They are
not paths in this container. `docker run -v /workspace/fixtures:/etc/mosquitto`
from in here asks the *host* for `/workspace/fixtures`, which usually does not
exist — and the daemon then creates it empty rather than failing, so the service
starts with defaults and the test fails somewhere else entirely. Pass the host
path (the one you mounted at `/workspace`), or hand the sibling its data another
way.

**Reaching a service the sibling publishes.** From inside this container,
`127.0.0.1` is this container — so a broker the sibling published on the *host's*
loopback is not there. `host.docker.internal` is the address that reaches it:
Docker Desktop resolves it with no extra flag, and on Linux it takes
`--add-host=host.docker.internal:host-gateway` on this container plus a service
published on `0.0.0.0` rather than on loopback. Whichever the consuming project
picks, the address it hands its tests has to resolve *in here*.

## Verifying the Pins

The image records what it was built with as OCI labels, so a project that pins the
same tools can assert the two agree rather than trusting the tag:

```bash
# inspect reads the local copy only, and on a missing image jq gets empty input
# and prints nothing - pull first
docker pull ghcr.io/jethome-iot/jethome-dev-host:latest
docker inspect --format '{{json .Config.Labels}}' \
  ghcr.io/jethome-iot/jethome-dev-host:latest | jq .
```

```text
dev.jethome.clang.version                             # the compiler's major only
dev.jethome.clang-tidy.version, …clang-format.version
dev.jethome.ruff.version, …mypy.version, …pytest.version, …pytest-xdist.version, …jsonschema.version
dev.jethome.segno.version, …zxing-cpp.version, …paho-mqtt.version
dev.jethome.lychee.version, …docker-cli.version
dev.jethome.node.version                              # exact version, no leading v
```

`dev.jethome.clang.version` is coarser than its neighbours on purpose: clang comes
from the Ubuntu archive, which picks the point release, and the major is what the
Ubuntu base decides. Everything else in that list is an exact version.
`dev.jethome.node.version` is the bare number — `node --version` prints it with a
`v` in front — so a project whose `.nvmrc` holds an exact version compares the two
after stripping that file's optional `v` and any comment, which nvm allows there.
npm and corepack come with that Node release and have no label of their own.

Alongside them the image carries the standard OCI identity labels —
`org.opencontainers.image.version` (this variant's published tag),
`.base.name`, `.source` and `.description`. Those describe the image; the
`dev.jethome.*` ones above are what a consumer asserts against. There is no
`.licenses`: OCI defines it as the licence of the software *inside*, and this
image carries GCC and binutils under GPL-3.0 alongside a distribution's worth of
packages — `MIT` is the repository's own licence and would be a wrong answer to
the question that field asks.

The Python environment carries its own snapshot at `/opt/qa-packages.txt`
(`pip freeze` as of the build), which includes the transitive dependencies the
labels do not name.

## What It Does Not Carry

- **No Docker daemon.** The client is present, but it needs a daemon to talk to:
  mount the host's socket and the containers it starts are siblings of this one,
  never children of it ([Starting sibling containers](#starting-sibling-containers)).
- **No CLI plugins at all** — no `compose`, and no `buildx` either: the client is
  extracted from Docker's static release, which ships none. A service record
  spelled as `docker run` needs nothing else; one spelled as a compose file does.
  `docker build` still works, because the daemon builds — it falls back to the
  classic builder, so BuildKit-only Dockerfile features are out.
- **No pnpm or yarn of its own.** Both are corepack shims, and the first run in
  a container fetches the version the project names — from the network
  ([Frontend](#frontend)). A project with no `packageManager` field gets
  whatever corepack picks for it, which is exactly the drift the field exists to
  stop.
- **No Node headers.** `include/` is left out of the Node install: this Node
  build does not look for headers under its own prefix, so node-gyp downloads
  the matching set itself when a native addon compiles, and the copy here would
  go unread.
- **No libc++.** clang links the image's libstdc++, the same one GCC does, so a
  clang build differs from a GCC build in the compiler alone.
- **No cross-compilers and no target SDKs.** Firmware targets are the job of the
  other images in [the repository index](../../README.md#current-images).
- **No test framework and no third-party C/C++ libraries.** GoogleTest, GMock
  and an MQTT client are not here: a project fetches them at the versions it pins
  (CMake's `FetchContent`, CPM and the like), so its build is the same on any
  machine. A system copy would not be a fallback but a trap — a `find_package` or
  `find_library` left in a project would quietly resolve to it instead of failing.
- **The distribution's Python**, not a specific minor. If a project's own CI pins
  an interpreter version, its `pytest` legs run here on a different one; linters
  are unaffected where the target version is set in configuration
  (`python_version` for mypy, `target-version` for ruff) rather than taken from
  the interpreter.

## Usage Examples

### CI/CD Integration

**GitHub Actions:**

```yaml
name: Build and test

on: [push, pull_request]

jobs:
  posix:
    runs-on: ubuntu-latest
    container:
      image: ghcr.io/jethome-iot/jethome-dev-host:latest

    steps:
      - uses: actions/checkout@v7

      - name: Configure and build
        run: |
          cmake -S . -B build -G Ninja
          cmake --build build

      - name: Test
        run: ctest --test-dir build --output-on-failure

      - name: Lint
        run: |
          ruff check .
          mypy
```

A job that also needs the daemon — one that stands a service up as a sibling
container — asks for the socket through `container.options`, and only on a
trigger whose code is trusted (see the warning in
[Starting sibling containers](#starting-sibling-containers)):

```yaml
    container:
      image: ghcr.io/jethome-iot/jethome-dev-host:latest
      options: --volume /var/run/docker.sock:/var/run/docker.sock
```

**GitLab CI:**

```yaml
posix:
  image: ghcr.io/jethome-iot/jethome-dev-host:latest

  script:
    - cmake -S . -B build -G Ninja
    - cmake --build build
    - ctest --test-dir build --output-on-failure
```

### Keeping the Pin Current

Renovate skips these tags out of the box, and does it silently: its Docker
versioning reads a bare version number and nothing else. The part-count is not
the problem — it takes `1`, `1.1` and `1.1.0` alike — the `ubuntu-` in front of it
is, so every tag here parses to nothing and is dropped — no error, no pull request, no signal
that updates stopped. A `regex:` versioning makes them readable:

```json
{
  "packageRules": [
    {
      "matchDatasources": ["docker"],
      "matchPackageNames": ["ghcr.io/jethome-iot/jethome-dev-host"],
      "versioning": "regex:^ubuntu-(?<major>\\d+)\\.(?<minor>\\d+)$",
      "pinDigests": true
    }
  ]
}
```

The anchors are what keep the derived names out, and the reason is not that a
derived name would look like a *newer* version — it would not. Without the
anchors, `<version>-sha-<short-commit>` and `<version>-r<run-id>.<attempt>` parse
to the **same** version as the plain tag, and Renovate, choosing among names that
compare equal, can rewrite the pin onto one of them. That is how a pin ends up on
a mutable commit tag by itself. Checked against the live tag list: the pattern
above matches the version tags and nothing else.

**The config only produces updates for a dependency pinned to a version tag.**
`latest` does not parse under it and neither does a revision tag, both by design —
so a job pinned to either gets no pull requests at all, which is the silence this
block is about. That is correct for a revision tag, which names one build that
nothing can update; it is not what anyone wants from `latest`. The CI examples
above pin `latest` for brevity — a job that wants updates pins the version tag
instead.

`pinDigests` keeps the tag in place for readability and appends `@sha256:<digest>`
beside it, so what actually runs is the one identity nothing can move.

**Dependabot is not an alternative here.** It does not read a workflow's
`container:` at all — [dependabot/dependabot-core#5819][dd] has been open since
2022 — so an image pinned in a job container is invisible to it whatever
ecosystems are configured. Renovate reads both `container:` and `services:`.

[dd]: https://github.com/dependabot/dependabot-core/issues/5819

### Sanitizer Builds

```bash
docker run --rm -u $(id -u):$(id -g) -v $(pwd):/workspace \
  ghcr.io/jethome-iot/jethome-dev-host:latest \
  bash -c 'cmake -S . -B build-asan -G Ninja \
             -DCMAKE_BUILD_TYPE=Debug \
             -DCMAKE_CXX_FLAGS="-fsanitize=address,undefined" && \
           cmake --build build-asan'
```

**A second ASan build with clang.** GCC keeps every local of a function's
outermost block alive until that block ends — including while the destructors of
objects declared *earlier* run, although C++ has ended those locals' lifetimes by
then. So a callback, timer or posted closure that reads such a local from a
destructor passes under GCC's ASan, with `-fsanitize-address-use-after-scope` or
without it. clang's ASan reports it as `stack-use-after-scope`. A build of the same
tree with clang catches that class; the GCC build stays, being the one the product
ships:

```bash
IMAGE=ghcr.io/jethome-iot/jethome-dev-host:latest
# inspect reads the local copy only: without the pull a fresh machine gets an
# empty CLANG and a compiler named `clang-`
docker pull "$IMAGE"
CLANG=$(docker inspect --format '{{index .Config.Labels "dev.jethome.clang.version"}}' "$IMAGE")

docker run --rm -u $(id -u):$(id -g) -v $(pwd):/workspace -e CLANG="$CLANG" "$IMAGE" \
  bash -c 'cmake -S . -B build-asan-clang -G Ninja \
             -DCMAKE_BUILD_TYPE=Debug \
             -DCMAKE_C_COMPILER=clang-$CLANG \
             -DCMAKE_CXX_COMPILER=clang++-$CLANG \
             -DCMAKE_CXX_FLAGS="-fsanitize=address" && \
           cmake --build build-asan-clang && \
           ctest --test-dir build-asan-clang --output-on-failure'
```

The compiler is named by its major, read from the image's own label, because
clang is present only under its versioned name — `cc` and `c++` are GCC. The
image's build proves the pairing works: its last layer runs
[`smoke/verify-clang.sh`](./smoke/verify-clang.sh), which compiles
[`smoke/use-after-scope.cpp`](./smoke/use-after-scope.cpp) with clang's ASan and
fails unless the report says `stack-use-after-scope` and names the source line.

## Environment Variables

```
VIRTUAL_ENV=/opt/qa-venv           # the QA virtualenv, first on PATH
HOME=/home/build                   # the invoking uid has no home directory; 1777
CCACHE_DIR=/opt/ccache             # 1777; mount a volume to persist it
CMAKE_C_COMPILER_LAUNCHER=ccache   # what actually puts ccache in the build
CMAKE_CXX_COMPILER_LAUNCHER=ccache # override with -DCMAKE_CXX_COMPILER_LAUNCHER=
CMAKE_EXPORT_COMPILE_COMMANDS=ON   # so clang-tidy -p <build-dir> just works
COREPACK_ENABLE_DOWNLOAD_PROMPT=0  # pnpm's first download does not stop to ask
COREPACK_ENV_FILE=0                # a checkout's .corepack.env is not read
```

Your project files live in `/workspace` (mount as volume).

## Building the Image

### Standard Build

```bash
cd images/host
docker build -t jethome-dev-host:local .
```

Or from the repository root: `./scripts/build.sh host`.

### Custom Build Arguments

```bash
docker build \
  --build-arg UBUNTU_BASE_TAG=<tag> \
  --build-arg CLANG_TIDY_VERSION=<version> \
  -t jethome-dev-host:local .
```

Available build arguments (defaults: see the Dockerfile):
- `UBUNTU_BASE_TAG` — the Ubuntu base image tag; the only argument CI passes, and
  the one the image tag names
- `RUFF_VERSION`, `MYPY_VERSION`, `PYTEST_VERSION`, `PYTEST_XDIST_VERSION`,
  `JSONSCHEMA_VERSION` — the Python QA tools
- `SEGNO_VERSION`, `ZXING_CPP_VERSION` — the QR encoder and decoder. zxing-cpp is
  installed from a wheel only, so a version with no wheel for the platform fails
  the build rather than compiling from source
- `PAHO_MQTT_VERSION` — the MQTT client
- `CLANG_FORMAT_VERSION`, `CLANG_TIDY_VERSION` — the LLVM tools; the verification
  layer asserts the installed binaries report these numbers
- `CLANG_VERSION` — the clang major taken from the Ubuntu archive
  (`clang-<version>`, `libclang-rt-<version>-dev`, `llvm-<version>`). It has to be a
  major that base ships, so it moves together with `UBUNTU_BASE_TAG`
- `LYCHEE_VERSION`, `LYCHEE_SHA256_AMD64`, `LYCHEE_SHA256_ARM64` — the link
  checker's release and its per-architecture checksums; a version bump edits all
  three
- `DOCKER_VERSION`, `DOCKER_SHA256_AMD64`, `DOCKER_SHA256_ARM64` — the Docker
  client, taken from Docker's static release and verified the same way. Docker
  publishes no `.sha256` beside those tarballs, so both sums are literals here and
  a bump recomputes them
- `NODE_VERSION`, `NODE_SHA256_AMD64`, `NODE_SHA256_ARM64` — Node.js, from its
  release tarball, without the leading `v`. The sums are copied out of the
  release's signed `SHASUMS256.txt` once its signature checks out, never fetched
  at build time. Newer Node lines stop bundling corepack, so a bump onto one of
  them also has to install it — the comment at `NODE_VERSION` in the Dockerfile
  says from which line

The last layer of the build is a verification step, and it asserts rather than
lists: it prints every tool's version, requires the two clang tools, the Docker
client and `node` to report the pinned numbers, `pytest` to list `pytest-xdist`
among its plugins at its pinned version, `jsonschema`, `segno`, `zxing-cpp` and
`paho-mqtt` to appear at their pinned versions in the freeze and `pnpm` to resolve to corepack's shim — which must ignore a checkout's `.corepack.env`, shown by
refusing a `packageManager` URL that file re-enables — then runs [`smoke/verify.sh`](./smoke/verify.sh). That
configures, builds and `ctest`s the small CMake project beside it — proving that
an ordinary CMake project builds with Ninja, finds Threads, links and runs a
thread, that CMake took the ccache launcher, and that it wrote the compile
database. It then runs `clang-tidy` over that project's own source
against the compile database the build wrote, so an analyzer that answers
`--version` but cannot find its resource directory fails the image instead of the
user's first run. It runs [`smoke/test_xdist.py`](./smoke/test_xdist.py) with
`pytest -n auto`, the way a consumer parallelises its suite (capped at two
workers), and the test requires that it ran in an xdist worker — so a plugin missing, not loading, or incompatible
with the pinned pytest fails the image. In the same run
[`smoke/test_qr.py`](./smoke/test_qr.py) encodes a QR code with segno and reads it
back with zxing-cpp, which is what exercises zxing-cpp's native part on the
platform at hand, and [`smoke/test_mqtt.py`](./smoke/test_mqtt.py) creates a
paho-mqtt client and requires the installed version to equal `PAHO_MQTT_VERSION`
— in the build the ARG the label is written from, against a published image the
label itself. And it checks that none of the libraries
this image dropped — GoogleTest, GMock, paho.mqtt.c — has come back. Last, the layer runs
[`smoke/verify-clang.sh`](./smoke/verify-clang.sh) with the clang major. That
builds [`smoke/use-after-scope.cpp`](./smoke/use-after-scope.cpp) with clang's
ASan and requires a symbolized `stack-use-after-scope` report — the one assertion
that catches a missing compiler, a missing or mismatched runtime, and a missing
symbolizer alike — after checking that clang takes its libstdc++ from the same GCC
installation `gcc` is, and that `cc` and `c++` are still GCC. The layer ends by
requiring `/home/build` and `/tmp` to be as empty as they started, since anything
a root-run build caches there would be unwritable for the uid you run the image
as.

The sources and both scripts stay in the image at `/opt/smoke-src`, so the same
checks run against a published image:

```bash
IMAGE=ghcr.io/jethome-iot/jethome-dev-host:latest
# The clang major and the paho-mqtt version come from the image's own labels, so
# this does not repeat a number that lives in the Dockerfile - and paho-mqtt is
# checked against its label, which is what a consumer pins against. inspect reads
# the local copy only, hence the pull
docker pull "$IMAGE"
CLANG=$(docker inspect --format '{{index .Config.Labels "dev.jethome.clang.version"}}' "$IMAGE")
PAHO=$(docker inspect --format '{{index .Config.Labels "dev.jethome.paho-mqtt.version"}}' "$IMAGE")

docker run --rm -e PAHO_MQTT_VERSION="$PAHO" "$IMAGE" sh /opt/smoke-src/verify.sh /tmp/smoke
# clang's ASan must catch the probe's use-after-scope, with a symbolized report
docker run --rm "$IMAGE" sh /opt/smoke-src/verify-clang.sh "$CLANG"
```

### Multi-Platform Support

This image is built for both **linux/amd64** and **linux/arm64**, each on a runner
of its own architecture. Docker pulls the right one for your machine — an Apple
Silicon developer gets a native image rather than an emulated one.

## Additional Resources

- [clang-tidy](https://clang.llvm.org/extra/clang-tidy/)
- [lychee](https://lychee.cli.rs/)
- [corepack](https://github.com/nodejs/corepack)

## License

MIT License - see [LICENSE](../../LICENSE) file.

## Related Images

- [All images in this repository](../../README.md#current-images)
