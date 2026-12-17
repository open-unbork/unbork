# unbork packaging Makefile
# Build orchestration for venv, frontend, tarball, deb, rpm

SHELL := /bin/bash

# --- Variables ---
VERSION      ?= $(shell grep '^version' ../backend/pyproject.toml 2>/dev/null | head -1 | sed 's/.*= *"\(.*\)"/\1/' || echo "0.1.0")
ARCH         ?= amd64
PYTHON       ?= python3.12
DESTDIR      ?= $(CURDIR)/staging
PREFIX       ?= /usr/lib/unbork
DIST         ?= $(CURDIR)/dist

# Build metadata baked into backend/app/_build_info.py at package time
# so the runtime /api/version endpoint can report it for non-Docker
# installs (.deb / .rpm / .tar.gz). Defaults come from the local git
# checkout and the wall clock; override from CI to inject the canonical
# release SHA + build date.
COMMIT_SHA   ?= $(shell git rev-parse HEAD 2>/dev/null || echo "")
BUILD_DATE   ?= $(shell date -u +'%Y-%m-%dT%H:%M:%SZ')

# --- Phony targets ---
.PHONY: help build build-venv _build-venv copy-backend build-frontend _build-frontend bake-build-info notices clean deb rpm tarball all

# --- Default ---
help:
	@echo "unbork packaging targets:"
	@echo ""
	@echo "  build           Build all components (venv + frontend)"
	@echo "  build-venv      Create Python venv with production dependencies"
	@echo "  copy-backend    Copy the backend source into staging (every build)"
	@echo "  build-frontend  Build Next.js static export"
	@echo "  deb             Build .deb package (requires nfpm)"
	@echo "  rpm             Build .rpm package (requires nfpm)"
	@echo "  tarball         Build installable tarball"
	@echo "  all             Build tarball + deb + rpm"
	@echo "  clean           Remove staging directory and dist/"
	@echo ""
	@echo "Variables:"
	@echo "  VERSION=$(VERSION)  ARCH=$(ARCH)  PYTHON=$(PYTHON)"
	@echo "  DESTDIR=$(DESTDIR)  PREFIX=$(PREFIX)"

# --- Aggregate ---
build: build-venv copy-backend build-frontend bake-build-info notices

# --- bake-build-info ---
# Always re-runs (no skip-if-cached check) so a rebuild with a fresh
# COMMIT_SHA / BUILD_DATE updates the staged file. Skips silently when
# COMMIT_SHA is empty (e.g. building outside a git checkout) — the
# runtime then reports a "dev build".
bake-build-info:
	@if [ -z "$(COMMIT_SHA)" ]; then \
		echo "[bake-build-info] COMMIT_SHA empty — skipping (runtime will report dev build)"; \
	else \
		echo "[bake-build-info] Writing _build_info.py (sha=$(COMMIT_SHA), date=$(BUILD_DATE))"; \
		mkdir -p $(DESTDIR)$(PREFIX)/backend/app; \
		printf 'COMMIT_SHA = "%s"\nBUILD_DATE = "%s"\n' "$(COMMIT_SHA)" "$(BUILD_DATE)" \
			> $(DESTDIR)$(PREFIX)/backend/app/_build_info.py; \
	fi

# --- build-venv ---
build-venv:
	@if [ -x $(DESTDIR)$(PREFIX)/venv/bin/ansible-playbook ]; then \
		echo "[build-venv] venv already built — skipping"; \
	else \
		$(MAKE) _build-venv; \
	fi

_build-venv:
	@echo "[build-venv] Creating Python venv..."
	@mkdir -p $(DESTDIR)$(PREFIX)
	$(PYTHON) -m venv $(DESTDIR)$(PREFIX)/venv
	$(DESTDIR)$(PREFIX)/venv/bin/pip install --upgrade pip --quiet
	@echo "[build-venv] Installing backend dependencies..."
	@# setuptools' dynamic version reads a VERSION file relative to
	@# backend/pyproject.toml, but the source of truth lives at the repo
	@# root. Stage it in so the installed unbork-backend dist-metadata
	@# carries the real version (otherwise it builds as 0.0.0 and
	@# /api/version reports 0.0.0). backend/VERSION is gitignored.
	cp ../VERSION ../backend/VERSION
	@# Dependencies come from backend/uv.lock, not from re-resolving the
	@# `>=` floors in pyproject.toml. `pip install ../backend/` did the
	@# latter, which meant the .deb a user installs carried a *different*
	@# dependency set than the one CI tested and Trivy scanned, the same
	@# VERSION built twice on different days differed, and anything
	@# compromised upstream between CI and the release job landed in a
	@# signed-looking artefact. The Docker image and CI have always used
	@# `uv export --frozen`; this is the release path catching up.
	@#
	@# `uv export` emits a hash for every pinned distribution, and
	@# --require-hashes makes pip refuse anything whose download does not
	@# match — so a compromised index cannot substitute a package even if
	@# the version is right. The project itself is installed separately
	@# with --no-deps: it is built from this tree, has no hash to check,
	@# and its dependencies are already satisfied above.
	@echo "[build-venv] Exporting locked dependencies..."
	cd ../backend && uv export --frozen --no-emit-project --format requirements-txt \
		-o $(CURDIR)/staging-requirements.txt
	$(DESTDIR)$(PREFIX)/venv/bin/pip install --no-cache-dir --quiet \
		--require-hashes --no-deps -r $(CURDIR)/staging-requirements.txt
	$(DESTDIR)$(PREFIX)/venv/bin/pip install --no-cache-dir --quiet --no-deps ../backend/
	@rm -f $(CURDIR)/staging-requirements.txt
	@echo "[build-venv] Fixing shebangs..."
	@find $(DESTDIR)$(PREFIX)/venv/bin -maxdepth 1 -type f | while read f; do \
		head -c2 "$$f" | grep -q '^#!' && sed -i "1s|$(DESTDIR)||g" "$$f" || true; \
	done
	@echo "[build-venv] Relocating venv to the target system python..."
	@# The venv is created with whatever python3.12 built it. In CI that is
	@# a tool-cache python (e.g. /opt/hostedtoolcache/...) whose path does
	@# NOT exist on the target host, leaving venv/bin/python a dangling
	@# symlink and the install broken. Repoint bin/python* and pyvenv.cfg
	@# at the distro python3.12 the package depends on — /usr/bin/python3.12
	@# on both Ubuntu 24.04 and Rocky 9 — so the installed venv actually
	@# runs. (Safe: the venv's 3.12.x site-packages are ABI-compatible with
	@# the target's 3.12.x interpreter.)
	@ln -sfn /usr/bin/python3.12 $(DESTDIR)$(PREFIX)/venv/bin/python3.12
	@ln -sfn python3.12 $(DESTDIR)$(PREFIX)/venv/bin/python3
	@ln -sfn python3.12 $(DESTDIR)$(PREFIX)/venv/bin/python
	@sed -i "s|^home = .*|home = /usr/bin|" $(DESTDIR)$(PREFIX)/venv/pyvenv.cfg
	@sed -i "s|^executable = .*|executable = /usr/bin/python3.12|" $(DESTDIR)$(PREFIX)/venv/pyvenv.cfg
	@echo "[build-venv] Stripping bytecode..."
	@find $(DESTDIR)$(PREFIX)/venv -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; true
	@find $(DESTDIR)$(PREFIX)/venv -name "*.pyc" -delete 2>/dev/null; true
	@test -x $(DESTDIR)$(PREFIX)/venv/bin/ansible-playbook \
		|| (echo "ERROR: ansible-playbook not found in venv — check backend dependencies" && exit 1)
	@echo "✓ venv built at $(DESTDIR)$(PREFIX)/venv"

# --- copy-backend ---
# Always runs, unlike build-venv, which is skipped once its venv exists:
# the backend source used to be copied inside it, so a rebuild without
# --clean packaged the previous source (PR-34). The old copy is removed
# first so a deleted module does not survive either; bake-build-info runs
# after this and writes _build_info.py into the fresh copy.
copy-backend:
	@echo "[copy-backend] Copying backend source..."
	@rm -rf $(DESTDIR)$(PREFIX)/backend/app $(DESTDIR)$(PREFIX)/backend/alembic \
		$(DESTDIR)$(PREFIX)/backend/alembic.ini
	@mkdir -p $(DESTDIR)$(PREFIX)/backend
	@cp -r ../backend/app ../backend/alembic ../backend/alembic.ini $(DESTDIR)$(PREFIX)/backend/
	@# A leftover bundled-pack checkout from an old dev clone; nothing
	@# reads it any more, so keep it out of the package.
	@rm -rf $(DESTDIR)$(PREFIX)/backend/app/ansible
	@find $(DESTDIR)$(PREFIX)/backend -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; true

# --- build-frontend ---
build-frontend:
	@if [ -d $(DESTDIR)$(PREFIX)/frontend/out ]; then \
		echo "[build-frontend] frontend already built — skipping"; \
	else \
		$(MAKE) _build-frontend; \
	fi

_build-frontend:
	@echo "[build-frontend] Building Next.js static export..."
	cd ../frontend && npm ci --silent
	cd ../frontend && npm run build
	@mkdir -p $(DESTDIR)$(PREFIX)/frontend
	cp -r ../frontend/out $(DESTDIR)$(PREFIX)/frontend/out
	@echo "✓ frontend built at $(DESTDIR)$(PREFIX)/frontend/out"

# --- notices ---
# LICENSE, SOURCE-OFFER.md and THIRD-PARTY-NOTICES in /usr/share/doc/unbork
# (S-010), as in the image. The notices list the staged venv's Python
# packages and the npm packages the pages ship; the packages carry no
# Debian packages of their own. Fails on an unknown or AGPL-incompatible
# licence (licence-overrides.toml for reviewed exceptions).
DOCDIR := $(DESTDIR)/usr/share/doc/unbork
notices: build-venv build-frontend
	@mkdir -p $(DOCDIR)
	cp ../LICENSE ../SOURCE-OFFER.md $(DOCDIR)/
	cd ../frontend && node scripts/licences.mjs > $(CURDIR)/frontend-licences.json
	$(PYTHON) ../backend/scripts/third_party_notices.py \
		--site $$(ls -d $(DESTDIR)$(PREFIX)/venv/lib/python3*/site-packages | head -1) \
		--frontend $(CURDIR)/frontend-licences.json \
		--overrides licence-overrides.toml \
		--out $(DOCDIR)/THIRD-PARTY-NOTICES
	@# Also next to the code: minimal images and some sites exclude
	@# /usr/share/doc from dpkg installs, and the notices must survive that.
	cp $(DOCDIR)/LICENSE $(DOCDIR)/SOURCE-OFFER.md $(DOCDIR)/THIRD-PARTY-NOTICES $(DESTDIR)$(PREFIX)/
	@rm -f $(CURDIR)/frontend-licences.json

# --- clean ---
clean:
	rm -rf $(DESTDIR) $(DIST)
	@echo "✓ cleaned staging and dist directories"

# --- Packaging targets ---

TARBALL_NAME := unbork-$(VERSION)-linux-$(ARCH).tar.gz
TARBALL_DIR  := unbork-$(VERSION)-linux-$(ARCH)

deb: build
	@mkdir -p $(DIST)
	VERSION=$(VERSION) nfpm pkg --packager deb --config nfpm.yaml --target $(DIST)/
	@echo "✓ .deb built: $$(ls $(DIST)/unbork_*.deb | tail -1)"

rpm: build
	@mkdir -p $(DIST)
	VERSION=$(VERSION) nfpm pkg --packager rpm --config nfpm.yaml --target $(DIST)/
	@echo "✓ .rpm built: $$(ls $(DIST)/unbork-*.rpm | tail -1)"

tarball: build
	@mkdir -p $(DIST)/$(TARBALL_DIR)
	@echo "[tarball] Assembling tarball directory..."
	cp -r $(DESTDIR)/. $(DIST)/$(TARBALL_DIR)/
	cp install.sh uninstall.sh $(DIST)/$(TARBALL_DIR)/
	chmod +x $(DIST)/$(TARBALL_DIR)/install.sh $(DIST)/$(TARBALL_DIR)/uninstall.sh
	@# install.sh expects systemd/, tmpfiles.d/, and etc/ at the
	@# tarball root (parallel to install.sh). nfpm pulls these into
	@# the .deb / .rpm directly via nfpm.yaml; the tarball has to
	@# bundle them here.
	@mkdir -p $(DIST)/$(TARBALL_DIR)/systemd $(DIST)/$(TARBALL_DIR)/tmpfiles.d $(DIST)/$(TARBALL_DIR)/etc
	cp systemd/unbork.service $(DIST)/$(TARBALL_DIR)/systemd/
	cp tmpfiles.d/unbork.conf $(DIST)/$(TARBALL_DIR)/tmpfiles.d/
	cp etc/unbork.toml $(DIST)/$(TARBALL_DIR)/etc/
	@# The licence, notices and source offer, at the tarball root too so
	@# they are visible before anything is installed.
	cp $(DOCDIR)/LICENSE $(DOCDIR)/SOURCE-OFFER.md $(DOCDIR)/THIRD-PARTY-NOTICES $(DIST)/$(TARBALL_DIR)/
	@echo "[tarball] Creating archive..."
	tar -czf $(DIST)/$(TARBALL_NAME) -C $(DIST) $(TARBALL_DIR)
	rm -rf $(DIST)/$(TARBALL_DIR)
	@echo "✓ tarball: $(DIST)/$(TARBALL_NAME)"
	@sha256sum $(DIST)/$(TARBALL_NAME)

all: tarball deb rpm
	@echo ""
	@echo "=== Build complete ==="
	@ls -lh $(DIST)/
