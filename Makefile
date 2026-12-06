.PHONY: dev build test lint install clean

# Development
dev-backend:
	cd backend && python3 -m fanmanager.ctrl --sim &
	cd backend && python3 -m fanmanager.web

dev-frontend:
	cd frontend && npm run dev

dev: dev-backend

# Build
build: build-backend build-frontend

build-backend:
	cd backend && pip3 install -e .

build-frontend:
	cd frontend && npm ci && npm run build

# Testing
test:
	cd backend && python3 -m pytest tests/ -v

test-sim:
	cd backend && python3 -m pytest tests/ -v --tb=short

# Linting
lint:
	cd backend && ruff check src/ tests/

# Simulation CLI (no hardware required)
cli-discover:
	python3 cli/fanmanager.py --sim discover

cli-status:
	python3 cli/fanmanager.py --sim status

# Live two-process smoke test in simulation mode (macOS dev)
smoke:
	bash scripts/smoke-test.sh

# Install (on Proxmox host)
install: build
	sudo bash scripts/install.sh

uninstall:
	sudo bash scripts/uninstall.sh

upgrade: build
	sudo bash scripts/upgrade.sh

clean:
	rm -rf frontend/dist frontend/node_modules
	rm -rf backend/*.egg-info backend/**/__pycache__