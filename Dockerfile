ARG NODE_IMAGE=node:24-alpine
ARG PYTHON_IMAGE=python:3.14-slim-bookworm
ARG CALCULIX_IMAGE=build-calculix

FROM ${NODE_IMAGE} AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
COPY server/vibecatia/data/three_port_handle.json /server/vibecatia/data/three_port_handle.json
RUN npm run build

FROM ${PYTHON_IMAGE} AS native-runtime
RUN sed -i 's,http://deb.debian.org,https://deb.debian.org,g' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && if apt-cache show libarpack2t64 >/dev/null 2>&1; then arpack=libarpack2t64; else arpack=libarpack2; fi \
    && apt-get install -y --no-install-recommends "$arpack" fonts-wqy-zenhei gmsh libblas3 liblapack3 libgfortran5 libgl1 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

FROM native-runtime AS solver-compiler
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl bzip2 make gcc gfortran perl libarpack2-dev liblapack-dev libblas-dev \
    && rm -rf /var/lib/apt/lists/*

FROM solver-compiler AS build-calculix
WORKDIR /build
RUN curl --fail --location --retry 3 https://www.dhondt.de/ccx_2.23.src.tar.bz2 -o ccx.tar.bz2 \
    && echo '9c88385c10fb04f5dc6c4e98027a51bebdd8aee3920e05190d6c1dd08357d6e7  ccx.tar.bz2' | sha256sum -c - \
    && curl --fail --location --retry 3 https://www.netlib.org/linalg/spooles/spooles.2.2.tgz -o spooles.tgz \
    && echo 'a84559a0e987a1e423055ef4fdf3035d55b65bbe4bf915efaa1a35bef7f8c5dd  spooles.tgz' | sha256sum -c - \
    && tar -xjf ccx.tar.bz2 \
    && mkdir SPOOLES.2.2 \
    && tar -xzf spooles.tgz -C SPOOLES.2.2 \
    && make -C SPOOLES.2.2 lib CC=gcc CFLAGS='-O2 -std=gnu89' \
    && python -c "from pathlib import Path; p=Path('CalculiX/ccx_2.23/src/readnewmesh.c'); s=p.read_text(); lines=s.splitlines(keepends=True); assert lines[467].strip()=='return NULL;'; lines[467]='  return;\n'; p.write_text(''.join(lines))" \
    && sed -i 's/-DNETWORKOUT/-DNETWORKOUT -DCALCULIX_EXTERNAL_BEHAVIOURS_SUPPORT/' CalculiX/ccx_2.23/src/Makefile \
    && make -C CalculiX/ccx_2.23/src -j 4 ccx_2.23 \
       FFLAGS='-O2 -cpp -fallow-argument-mismatch' \
       LIBS='../../../SPOOLES.2.2/spooles.a -larpack -llapack -lblas -lpthread -ldl -lm -lc' \
    && install CalculiX/ccx_2.23/src/ccx_2.23 /usr/local/bin/ccx

FROM ${CALCULIX_IMAGE} AS calculix-source

FROM solver-compiler AS build-sheet-material
COPY server/vibecatia/native/sheet_hill48.c /build/sheet_hill48.c
RUN gcc -std=c11 -O2 -fPIC -shared -Wall -Wextra -Werror -Wno-unused-parameter \
    /build/sheet_hill48.c -lm -o /build/libVIBESHEET.so

FROM native-runtime AS app
ARG UV_VERSION=0.10.10
COPY --from=calculix-source /usr/local/bin/ccx /opt/vibecatia/solvers/ccx
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/server \
    UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    VIBECATIA_WEB_ROOT=/app/web/dist \
    PATH=/app/.venv/bin:/opt/vibecatia/solvers:$PATH
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv python -m pip install --no-cache-dir "uv==${UV_VERSION}" \
    && UV_LINK_MODE=copy uv sync --locked --no-dev --no-install-project --python 3.14 \
    && /app/.venv/bin/python -c 'import build123d; import scipy; import subprocess; assert subprocess.run(["gmsh", "--version"], check=False).returncode == 0; ccx = subprocess.run(["ccx", "-v"], capture_output=True, text=True); assert "Version" in ccx.stdout and ccx.returncode in {0, 201}'
COPY --from=build-sheet-material /build/libVIBESHEET.so /opt/vibecatia/solvers/libVIBESHEET.so
RUN --mount=type=bind,source=server/vibecatia/native/hill48_coupon.inp,target=/tmp/hill48_coupon.inp \
    check_dir="$(mktemp -d)" && cd "$check_dir" \
    && sed 's/{orientation}/0/' /tmp/hill48_coupon.inp > coupon.inp \
    && (LD_LIBRARY_PATH=/opt/vibecatia/solvers OMP_NUM_THREADS=1 ccx -i coupon > solver.log 2>&1 || { tail -40 solver.log; exit 1; }) \
    && grep -q 'internal state variables' coupon.dat && cd / && rm -r "$check_dir"
COPY server/ ./server/
COPY --from=web /web/dist ./web/dist
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin vibecatia
USER 10001
EXPOSE 8100
CMD ["uvicorn", "vibecatia.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8100"]
