# Запускать из WSL (Linux-оболочка). Основные команды: make help.
SHELL := /bin/bash
COMPOSE := docker compose --env-file .env -f deploy/compose.yml -f deploy/compose.dev.yml
SERVICES := api web payment_stub
SECRETS := postgres_password redis_password rabbitmq_password jwt_secret s3_access_key s3_secret_key payment_api_key payment_webhook_secret grafana_admin_password
# Ключи S3 для логов и резервных копий: у локального RustFS один ключ, поэтому по умолчанию это копии s3_*.
# Во внешнем S3 это отдельные сервисные аккаунты, файлы подменяются настоящими ключами (см. deploy/env.prod.example).
S3_COPIES := logs_s3_access_key:s3_access_key logs_s3_secret_key:s3_secret_key backup_s3_access_key:s3_access_key backup_s3_secret_key:s3_secret_key

# Необязательные секреты: создаются пустыми, пустой файл значит «выключено».
EMPTY_SECRETS := telegram_bot_token telegram_chat_id telegram_orders_bot_token

.DEFAULT_GOAL := help
.PHONY: help env secrets up up-full down logs migrate test e2e check-compose check-alerts lint fmt create-admin create-master seed e2e-prepare bench chaos load tls prod-secrets prod-build prod-up prod-up-full prod-local prod-down prod-seed prod-e2e backup backup-verify

help: ## Список команд
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

env: ## Создать .env из .env.example, если его нет
	@test -f .env || { cp .env.example .env; echo "создан .env"; }

secrets: ## Сгенерировать dev-секреты в deploy/secrets/dev (существующие не трогает)
	@mkdir -p deploy/secrets/dev
	@for n in $(SECRETS); do \
	  f=deploy/secrets/dev/$$n; \
	  if [ ! -f $$f ]; then \
	    openssl rand -base64 33 | tr -d '/+=\n' > $$f; \
	    chmod 644 $$f; \
	    echo "создан $$f"; \
	  fi; \
	done
	@for pair in $(S3_COPIES); do 	  n=$${pair%%:*}; src=$${pair##*:}; f=deploy/secrets/dev/$$n; 	  if [ ! -f $$f ]; then cp deploy/secrets/dev/$$src $$f; chmod 644 $$f; echo "создан $$f (копия $$src)"; fi; 	done
	@test -f deploy/secrets/dev/smtp_password || { : > deploy/secrets/dev/smtp_password; chmod 644 deploy/secrets/dev/smtp_password; echo "создан пустой deploy/secrets/dev/smtp_password (без входа в SMTP; настоящий пароль впишите сами)"; }
	@for n in $(EMPTY_SECRETS); do f=deploy/secrets/dev/$$n; [ -f $$f ] || { : > $$f; chmod 644 $$f; }; done
	# 644, а не 600: процессы в контейнерах (postgres, rabbitmq) работают не от владельца файла.
	# В prod права настраиваются на сервере, файлы лежат вне репозитория.

up: env secrets ## Поднять ядро (postgres, redis, rabbitmq + dev-инструменты)
	$(COMPOSE) up -d --build --wait

up-full: env secrets ## Ядро + логи, метрики и трассировка (профили logging, monitoring, tracing)
	OTEL_ENDPOINT=http://jaeger:4318 $(COMPOSE) --profile logging --profile monitoring --profile tracing up -d --build --wait

down: ## Остановить
	$(COMPOSE) --profile logging --profile monitoring --profile tracing down

logs: ## Логи всех контейнеров
	$(COMPOSE) logs -f --tail=100

migrate: env secrets ## Применить миграции (одноразовый контейнер migrate)
	$(COMPOSE) run --rm --build migrate

test: ## Unit + интеграционные тесты всех сервисов
	@for s in $(SERVICES); do \
	  echo "== $$s"; (cd services/$$s && uv run pytest) || exit 1; \
	done

# На свежей базе онлайн-оплата выключена (касса не подключена), а сценарии ниже оформляют заказы онлайн через заглушку:
# перед ними включаем её командой. Это только тестовый стек, на боевом сервере переключатель трогает администратор.
e2e-prepare: ## Включить онлайн-оплату на dev-стеке (нужна сценариям e2e, chaos и load)
	$(COMPOSE) run --rm migrate python -m app.cli set-setting online_payment_enabled on

e2e: e2e-prepare ## Сквозные сценарии на запущенном стеке: заказ и оплата, путь через сайт, метрики и трасса
	cd services/api && uv run python ../../scripts/e2e_payment.py
	cd services/api && uv run python ../../scripts/e2e_web.py
	cd services/api && uv run python ../../scripts/e2e_observability.py

check-compose: ## Проверить, что у всех сервисов настроена ротация Docker-логов
	python3 scripts/check_compose.py

# Образы те же, что в compose.yml: проверяется именно то, что будет запущено.
PROM_IMAGE = $(shell sed -n 's/^ *image: \(prom\/prometheus:.*\)/\1/p' deploy/compose.yml)
ALERTMANAGER_IMAGE = $(shell sed -n 's/^ *image: \(prom\/alertmanager:.*\)/\1/p' deploy/compose.yml)
check-alerts: ## Проверить правила алертов (с тестами) и настройку Alertmanager
	docker run --rm -v "$(CURDIR)/deploy/prometheus:/p:ro" -w /p --entrypoint promtool $(PROM_IMAGE) test rules alerts.test.yml
	docker run --rm -v "$(CURDIR)/deploy/prometheus:/etc/prometheus:ro" --entrypoint promtool $(PROM_IMAGE) check config /etc/prometheus/prometheus.yml
	docker run --rm -v "$(CURDIR)/deploy/alertmanager:/etc/alertmanager:ro" -v "$(CURDIR)/deploy/alertmanager/telegram.tmpl:/tmp/telegram.tmpl:ro" \
	  --entrypoint amtool $(ALERTMANAGER_IMAGE) check-config /etc/alertmanager/alertmanager.yml /etc/alertmanager/disabled.yml

lint: ## ruff + mypy
	@for s in $(SERVICES); do \
	  echo "== $$s"; \
	  (cd services/$$s && uv run ruff check . && uv run ruff format --check . && uv run mypy app tests) || exit 1; \
	done

fmt: ## ruff format
	@for s in $(SERVICES); do (cd services/$$s && uv run ruff check --fix . && uv run ruff format .); done

create-admin: ## Создать администратора: make create-admin EMAIL=you@example.com
	@test -n "$(EMAIL)" || { echo "укажите EMAIL=..."; exit 1; }
	$(COMPOSE) run --rm migrate python -m app.cli create-admin --email $(EMAIL)

create-master: ## Создать мастера ремонта: make create-master EMAIL=master@example.com
	@test -n "$(EMAIL)" || { echo "укажите EMAIL=..."; exit 1; }
	$(COMPOSE) run --rm migrate python -m app.cli create-user --email $(EMAIL) --role master

seed: env secrets ## Заполнить каталог демо-данными: make seed COUNT=5000 (пересоздаёт каталог)
	$(COMPOSE) run --rm migrate python -m app.cli seed --count $(or $(COUNT),5000) --reset

vehicles: ## Загрузить базу знаний по технике: make vehicles FILE=путь/к/архиву.zip (DRY=1 только проверит файл)
	@test -f "$(FILE)" || { echo "укажите FILE=путь к архиву"; exit 1; }
	$(COMPOSE) run --rm -T migrate python -m app.cli import-vehicles $(if $(DRY),--dry-run) - < "$(FILE)"

bench: ## Замер каталога до/после кэша (api должен быть запущен и каталог заполнен)
	cd services/api && uv run python ../../scripts/bench_catalog.py

chaos: e2e-prepare ## Хаос-сценарии: убить воркер, остановить RabbitMQ, Redis, Postgres (стек должен быть запущен; make up)
	cd services/api && uv run python ../../scripts/chaos.py

load: e2e-prepare ## Нагрузочные замеры Locust (каталог с кэшем и без, заказы при 1/2/4 воркерах); ~8 минут, стек должен быть запущен
	cd services/api && uv run python ../../scripts/load_matrix.py

# ---------------------------------------------------------------------------------------------- prod на этой машине
# Проверка prod-конфигурации локально: те же образы и тот же compose.prod.yml, что на сервере, но образы собираются здесь,
# сертификат самоподписанный (браузер предупредит), секреты отдельные от dev (deploy/secrets/prod).
GHCR_OWNER ?= stepan1709
PROD_TAG ?= local
PROD := SECRETS_DIR=./secrets/prod TAG=$(PROD_TAG) GHCR_OWNER=$(GHCR_OWNER) docker compose -p forsunki-prod --env-file .env -f deploy/compose.yml -f deploy/compose.prod.yml

tls: ## Самоподписанный сертификат для localhost в deploy/tls (для домена его заменит Let's Encrypt)
	@mkdir -p deploy/tls
	@test -f deploy/tls/privkey.pem || { openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
	  -keyout deploy/tls/privkey.pem -out deploy/tls/fullchain.pem -subj "/CN=localhost" \
	  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" 2>/dev/null && chmod 644 deploy/tls/*.pem && echo "создан deploy/tls"; }

prod-secrets: ## Секреты prod (deploy/secrets/prod) и пароль Kibana; существующие файлы не трогаются
	@mkdir -p deploy/secrets/prod
	@for n in $(SECRETS); do \
	  f=deploy/secrets/prod/$$n; \
	  if [ ! -f $$f ]; then openssl rand -base64 33 | tr -d '/+=\n' > $$f; chmod 644 $$f; echo "создан $$f"; fi; \
	done
	@for pair in $(S3_COPIES); do 	  n=$${pair%%:*}; src=$${pair##*:}; f=deploy/secrets/prod/$$n; 	  if [ ! -f $$f ]; then cp deploy/secrets/prod/$$src $$f; chmod 644 $$f; echo "создан $$f (копия $$src)"; fi; 	done
	@test -f deploy/secrets/prod/smtp_password || { : > deploy/secrets/prod/smtp_password; chmod 644 deploy/secrets/prod/smtp_password; echo "создан пустой deploy/secrets/prod/smtp_password: впишите пароль SMTP-аккаунта"; }
	@for n in $(EMPTY_SECRETS); do f=deploy/secrets/prod/$$n; [ -f $$f ] || { : > $$f; chmod 644 $$f; }; done
	@if [ ! -f deploy/secrets/prod/kibana_htpasswd ]; then \
	  pw=$$(openssl rand -base64 18 | tr -d '/+=\n'); \
	  echo "kibana:$$(openssl passwd -apr1 $$pw)" > deploy/secrets/prod/kibana_htpasswd; chmod 644 deploy/secrets/prod/kibana_htpasswd; \
	  echo $$pw > deploy/secrets/prod/kibana_password; echo "Kibana: пользователь kibana, пароль в deploy/secrets/prod/kibana_password"; \
	fi

prod-build: ## Собрать образы под именами GHCR с тегом PROD_TAG (по умолчанию local)
	docker build -f services/api/Dockerfile -t ghcr.io/$(GHCR_OWNER)/forsunki-api:$(PROD_TAG) .
	docker build -f services/web/Dockerfile -t ghcr.io/$(GHCR_OWNER)/forsunki-web:$(PROD_TAG) .
	docker build -f services/payment_stub/Dockerfile -t ghcr.io/$(GHCR_OWNER)/forsunki-payment-stub:$(PROD_TAG) .

# Два варианта запуска и два варианта хранилища (подробно в README, раздел про VPS):
#   make prod-up          вариант A: ядро + Prometheus и Grafana, логи только в S3 (ВМ 2 vCPU / 4 ГБ)
#   make prod-up-full     вариант B: то же + Elasticsearch и Kibana (ВМ 4 vCPU / 8 ГБ)
#   S3=external (по умолчанию) внешнее S3 (адрес и ключи в .env и deploy/secrets/prod), S3=local контейнер RustFS на этой машине
#   MONITORING=0 и LOGS=0 отключают Prometheus с Grafana и сборщик логов (проверка на одной машине и CI)
# prod-up включает mailsink: письма не уходят наружу (на сервере вместо него настоящий SMTP, см. env.prod.example).
S3 ?= external
MONITORING ?= 1
LOGS ?= 1
PROFILE_MONITORING_1 = --profile monitoring
PROFILE_LOGS_1 = $(STACK_PROFILES_$(STACK))
STACK_PROFILES_standard := --profile logs
STACK_PROFILES_full := --profile logging
STORAGE_PROFILES_external :=
STORAGE_PROFILES_local := --profile localstorage
FLUENT_CONF_standard := fluent-bit.conf
FLUENT_CONF_full := fluent-bit-elk.conf
BACKUP ?= $(if $(filter external,$(S3)),1,0)
PROFILE_BACKUP_1 = --profile backup
prod-up: STACK := standard
prod-up-full: STACK := full
prod-up prod-up-full: ## Поднять prod из уже собранных или скачанных образов (без сборки); вариант: prod-up или prod-up-full, хранилище: S3=external|local
	FLUENT_BIT_CONF=$(FLUENT_CONF_$(STACK)) $(PROD) --profile mailsink $(PROFILE_MONITORING_$(MONITORING)) $(PROFILE_LOGS_$(LOGS)) $(PROFILE_BACKUP_$(BACKUP)) $(STORAGE_PROFILES_$(S3)) up -d --wait

# Проверка prod на этой машине: хранилище всегда локальное (внешнего S3 тут нет).
prod-local: S3 := local
prod-local: MONITORING := 0
prod-local: LOGS := 0
prod-local: env prod-secrets tls prod-build prod-up ## Собрать образы и поднять prod на этой машине: https://localhost (dev-стек можно не останавливать)

prod-seed: ## Заполнить каталог prod-стека демо-данными: make prod-seed COUNT=500
	$(PROD) run --rm migrate python -m app.cli seed --count $(or $(COUNT),500) --reset

prod-vehicles: ## То же для prod-стека: make prod-vehicles FILE=путь/к/архиву.zip (DRY=1 только проверит файл)
	@test -f "$(FILE)" || { echo "укажите FILE=путь к архиву"; exit 1; }
	$(PROD) exec -T worker python -m app.cli import-vehicles $(if $(DRY),--dry-run) - < "$(FILE)"

prod-e2e: ## Сквозной сценарий через nginx и HTTPS на prod-стеке (перед ним включается онлайн-оплата заглушки)
	$(PROD) run --rm migrate python -m app.cli set-setting online_payment_enabled on
	cd services/api && WEB_URL=https://localhost E2E_VERIFY_TLS=0 uv run python ../../scripts/e2e_web.py

prod-down: ## Остановить prod, поднятый командой prod-local
	$(PROD) --profile mailsink --profile logs --profile logging --profile localstorage --profile monitoring --profile tracing --profile backup down

backup: ## Разовая резервная копия Postgres в S3 (работает на dev-стеке)
	$(COMPOSE) --profile backup run --rm --build backup python3 /app/backup.py --once

backup-verify: ## Восстановить последнюю копию во временную БД и сверить данные
	$(COMPOSE) --profile backup run --rm --build backup python3 /app/backup.py --verify
