# =====================================================================================
# PURPLEX MAKEFILE
# =====================================================================================
# Common commands for development and deployment
# =====================================================================================

.PHONY: help
help: ## Show this help message
	@echo "Purplex Development & Deployment Commands"
	@echo "========================================="
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

# =====================================================================================
# DEVELOPMENT COMMANDS
# =====================================================================================

.PHONY: dev
dev: ## Start development environment
	./start.sh

.PHONY: stop
stop: ## Stop development environment
	./stop.sh

.PHONY: install
install: ## Install all dependencies (pinned; edit requirements.in and run make lock to change)
	pip install -r requirements.txt
	pip install pre-commit bandit pip-audit
	cd purplex/client && yarn install --frozen-lockfile

.PHONY: install-hooks
install-hooks: ## Install pre-commit hooks for security scanning
	pre-commit install
	@echo "Pre-commit hooks installed. Security checks will run on every commit."

.PHONY: migrate
migrate: ## Run database migrations
	python manage.py migrate

.PHONY: makemigrations
makemigrations: ## Create new migrations
	python manage.py makemigrations

.PHONY: shell
shell: ## Open Django shell
	python manage.py shell

.PHONY: dbshell
dbshell: ## Open database shell
	python manage.py dbshell

.PHONY: createsuperuser
createsuperuser: ## Create superuser account
	python manage.py createsuperuser

.PHONY: populate
populate: ## Populate sample data
	python manage.py populate_comprehensive

# =====================================================================================
# TESTING COMMANDS
# =====================================================================================

.PHONY: test
test: ## Run all tests
	pytest

.PHONY: test-unit
test-unit: ## Run unit tests only
	pytest -m unit

.PHONY: test-integration
test-integration: ## Run integration tests only
	pytest -m integration

.PHONY: test-coverage
test-coverage: ## Run tests with coverage report
	pytest --cov=purplex --cov-report=html --cov-report=term

.PHONY: lint
lint: ## Run linters, same checks as CI (ruff + eslint, no auto-fix)
	ruff check purplex/
	ruff format --check purplex/
	cd purplex/client && yarn lint:check

.PHONY: format
format: ## Format Python code (ruff format + import sorting)
	ruff check --select I --fix purplex/
	ruff format purplex/

.PHONY: typecheck
typecheck: ## Run type checking
	mypy purplex/
	cd purplex/client && yarn typecheck

# =====================================================================================
# BUILD COMMANDS
# =====================================================================================

.PHONY: build
build: ## Build production Docker images
	docker build -t purplex-app:latest .

.PHONY: build-frontend
build-frontend: ## Build frontend for production
	cd purplex/client && yarn build

.PHONY: collectstatic
collectstatic: ## Collect static files
	python manage.py collectstatic --noinput

# =====================================================================================
# DOCKER COMMANDS
# =====================================================================================

.PHONY: docker-up
docker-up: ## Start Docker services
	docker-compose -f config/docker/development.yml up -d

.PHONY: docker-down
docker-down: ## Stop Docker services
	docker-compose -f config/docker/development.yml down

.PHONY: docker-logs
docker-logs: ## View Docker logs
	docker-compose -f config/docker/development.yml logs -f

.PHONY: docker-clean
docker-clean: ## Clean Docker resources
	docker-compose -f config/docker/development.yml down -v
	docker system prune -f

# =====================================================================================
# PRODUCTION COMMANDS
# =====================================================================================

.PHONY: prod-build
prod-build: ## Build for production
	docker build -t purplex-app:prod .

.PHONY: prod-up
prod-up: ## Start production services
	docker-compose -f config/docker/production.yml up -d

.PHONY: prod-down
prod-down: ## Stop production services
	docker-compose -f config/docker/production.yml down

.PHONY: prod-deploy
prod-deploy: ## Deploy to production
	./deploy/scripts/deploy_to_aws.sh

# =====================================================================================
# DATABASE COMMANDS
# =====================================================================================

.PHONY: db-backup
db-backup: ## Backup database
	pg_dump -h localhost -U purplex_user -d purplex > backup_$(shell date +%Y%m%d_%H%M%S).sql

.PHONY: db-restore
db-restore: ## Restore database from backup
	@echo "Usage: make db-restore FILE=backup_20240101_120000.sql"
	psql -h localhost -U purplex_user -d purplex < $(FILE)

.PHONY: db-reset
db-reset: ## Reset database (WARNING: Deletes all data!)
	python manage.py flush --noinput
	python manage.py migrate
	python manage.py populate_comprehensive

# =====================================================================================
# UTILITY COMMANDS
# =====================================================================================

.PHONY: clean
clean: ## Clean temporary files (Python caches under purplex/ and tests/, logs under logs/)
	find purplex tests -path purplex/client/node_modules -prune -o -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find purplex tests -path purplex/client/node_modules -prune -o -type f \( -name "*.pyc" -o -name "*.pyo" \) -exec rm -f {} +
	[ ! -d logs ] || find logs -type f -name "*.log" -delete
	rm -rf .pytest_cache/
	rm -rf htmlcov/
	rm -rf .coverage
	rm -rf purplex/client/dist/

.PHONY: requirements
requirements: lock ## Alias for make lock (requirements.txt is generated from requirements.in, never pip freeze)

.PHONY: check-security
check-security: ## Check for security vulnerabilities (Python + frontend)
	@echo "=== Python Dependency Scan (pip-audit) ==="
	pip-audit --strict --desc on
	@echo ""
	@echo "=== Python SAST Scan (Bandit) ==="
	bandit -r purplex/ -ll
	@echo ""
	@echo "=== Frontend Dependency Scan (yarn audit) ==="
	cd purplex/client && yarn audit --groups dependencies --level high

.PHONY: check-security-full
check-security-full: ## Full security scan including container images
	@echo "=== Running full security scan ==="
	$(MAKE) check-security
	@echo ""
	@echo "=== Secrets Scan (if trufflehog installed) ==="
	@which trufflehog > /dev/null && trufflehog filesystem . --only-verified || echo "trufflehog not installed, skipping"
	@echo ""
	@echo "=== Container Scan (if trivy installed) ==="
	@if which trivy > /dev/null; then \
		for target in Dockerfile Dockerfile.nginx docker/ config/docker/; do \
			trivy config $$target || exit 1; \
		done; \
	else \
		echo "trivy not installed, skipping"; \
	fi

.PHONY: check-dead-code
check-dead-code: ## Detect unused code with vulture
	vulture purplex/ vulture_whitelist.py \
		--min-confidence 80 \
		--exclude "**/migrations/**,**/tests/**,**/node_modules/**" \
		--ignore-names "view,exc_type,exc_val,exc_tb,check_revoked,page_token,schema_editor,application,beat_schedule"

.PHONY: check-dead-code-deep
check-dead-code-deep: ## Deep dead code scan (more false positives, needs manual review)
	vulture purplex/ vulture_whitelist.py \
		--min-confidence 60 \
		--exclude "**/migrations/**,**/tests/**,**/node_modules/**,**/admin.py" \
		--ignore-names "view,exc_type,exc_val,exc_tb,check_revoked,page_token,schema_editor,application,beat_schedule"

.PHONY: version
version: ## Show version
	@cat VERSION

.PHONY: bump-version
bump-version: ## Bump version number
	@echo "Current version: $$(cat VERSION)"
	@read -p "New version: " version; echo $$version > VERSION

.PHONY: lock
lock: ## Re-resolve requirements.in into the pinned requirements.txt (needs uv)
	uv pip compile requirements.in --python-version 3.11 --universal -o requirements.txt
