DOCKER_COMPOSE ?= docker compose
STACK_DIR := $(abspath .)

XIAN_CLI_DIR ?= ../xian-cli
XIAN_ABCI_DIR ?= ../xian-abci
XIAN_CONFIGS_DIR ?= ../xian-configs
XIAN_CONTRACTING_DIR ?= ../xian-contracting
XIAN_INTENTKIT_DIR ?= ../xian-intentkit
INTENTKIT ?= 0
ifeq ($(INTENTKIT),1)
MALACHITE_INTENTKIT_ARGS = --intentkit \
    $(if $(XIAN_INTENTKIT_PORT),--intentkit-port $(XIAN_INTENTKIT_PORT)) \
    $(if $(XIAN_INTENTKIT_API_PORT),--intentkit-api-port $(XIAN_INTENTKIT_API_PORT))
endif
XIAN_JS_DIR ?= ../xian-js
XIAN_PY_DIR ?= ../xian-py
XIAN_STACK_PYTHON ?= 3.14
VALIDATOR_IMAGE ?= xian-validator:local
XIAN_DOCKER_LOG_MAX_FILE_MB ?= 50
XIAN_DOCKER_LOG_MAX_FILES ?= 5
export XIAN_CLI_DIR := $(abspath $(XIAN_CLI_DIR))
export XIAN_ABCI_DIR := $(abspath $(XIAN_ABCI_DIR))
export XIAN_CONFIGS_DIR := $(abspath $(XIAN_CONFIGS_DIR))
export XIAN_CONTRACTING_DIR := $(abspath $(XIAN_CONTRACTING_DIR))
export XIAN_INTENTKIT_DIR := $(abspath $(XIAN_INTENTKIT_DIR))
export XIAN_PY_DIR := $(abspath $(XIAN_PY_DIR))

export XIAN_TX_FEE_MODE XIAN_MAX_TX_CHI XIAN_MAX_BLOCK_CHI
export XIAN_DOCKER_LOG_MAX_FILE_MB XIAN_DOCKER_LOG_MAX_FILES
export XIAN_CONTRACTS_DIR := $(abspath $(or $(XIAN_CONTRACTS_DIR),./contracts))
LOCALNET_NODES ?= 4
LOCALNET_E2E_NODE_BIN ?=
LOCALNET_E2E_NATIVE_APP_BIN ?=
LOCALNET_E2E_TEST_PROTOCOL_APP_BIN ?=
LOCALNET_E2E_BUILD ?= 1
LOCALNET_E2E_NODES ?= 5
LOCALNET_E2E_GENESIS_NETWORK ?= local
LOCALNET_E2E_BDS_NODE_INDEX ?= 0
LOCALNET_E2E_PORT_OFFSET ?=
LOCALNET_E2E_SEED ?= xian-localnet-testnet-e2e-v1
LOCALNET_E2E_LOG_LEVEL ?= INFO
LOCALNET_E2E_RPC_TIMEOUT_SECONDS ?= 180
LOCALNET_E2E_STATE_SAMPLE_NODES ?= 5
LOCALNET_E2E_APP_HASH_WINDOW ?= 5
LOCALNET_E2E_RECEIPT_WORKERS ?= 24
LOCALNET_E2E_INVARIANT_ROUNDS ?= 48
LOCALNET_E2E_PERIODIC_ROUNDS ?= 8
LOCALNET_E2E_PERIODIC_INTERVAL_SECONDS ?= 0.35
LOCALNET_E2E_BURST_COUNTER_OPS ?= 260
LOCALNET_E2E_DEX_ROUNDS ?= 8
LOCALNET_E2E_TRANSFER_FANOUT_OPS ?= 160
LOCALNET_E2E_CONTRACT_HEAVY_OPS ?= 96
LOCALNET_E2E_THROUGHPUT_WALLET_COUNT ?= 16
LOCALNET_E2E_THROUGHPUT_SUBMIT_WORKERS ?= 32
LOCALNET_E2E_CONTRACT_HEAVY_ROUNDS ?= 32
LOCALNET_E2E_CHAOS_CYCLES ?= 2
LOCALNET_E2E_CHAOS_LOAD_TRANSACTIONS ?= 8
LOCALNET_E2E_SOAK_DURATION_SECONDS ?= 90
LOCALNET_E2E_SOAK_BATCH_SIZE ?= 9
LOCALNET_E2E_SOAK_PROGRESS_INTERVAL_SECONDS ?= 20
LOCALNET_E2E_INTENTKIT_X402 ?= 0
LOCALNET_E2E_SUITE ?= core

CONTRACTING_COMPOSE = $(DOCKER_COMPOSE) -f docker-compose-contracting.yml

.PHONY: help print-env validate smoke release-safety localnet-e2e prepare-dirs \
        dev-contracting-shell dev-contracting-up dev-contracting-build dev-contracting-down

help:
	@printf '%s\n' \
		'Native Malachite development and validation:' \
		'  localnet-build       Build the native release executable and sync the application' \
		'  localnet-init        Initialize a private, source-backed validator group' \
		'  localnet-up          Start the validator group and wait for readiness' \
		'  localnet-status      Print native validator and application status' \
		'  localnet-logs        Print logs for LOCALNET_LOG_NODE (default: 0)' \
		'  localnet-down        Stop the group and preserve its home' \
		'  node-init/start/stop/status   Manage a separate single-validator development home' \
		'  localnet-e2e        Run the disposable five-validator suite' \
		'  graphql-rehearsal   Run the public GraphQL image against a real network' \
		'  abci-build          Build the local, unsigned Malachite node image' \
		'  validator-build     Package Rust consensus and application without Python' \
		'  validator-operator  Verify CLI, deployment and image handoff on both profiles' \
		'  validator-e2e       Build and rehearse both packaged validator profiles' \
		'  validate            Validate the release recipe and repository wiring' \
		'  smoke               Exercise native transaction relay and restart' \
		'  release-safety      Run the release qualification suite' \
		'  print-env           Show workspace and development paths'

print-env:
	@printf "XIAN_CLI_DIR=%s\n" "$(XIAN_CLI_DIR)"
	@printf "XIAN_ABCI_DIR=%s\n" "$(XIAN_ABCI_DIR)"
	@printf "XIAN_CONFIGS_DIR=%s\n" "$(XIAN_CONFIGS_DIR)"
	@printf "XIAN_CONTRACTING_DIR=%s\n" "$(XIAN_CONTRACTING_DIR)"
	@printf "XIAN_PY_DIR=%s\n" "$(XIAN_PY_DIR)"
	@printf "XIAN_CONTRACTS_DIR=%s\n" "$(XIAN_CONTRACTS_DIR)"
	@printf "XIAN_MALACHITE_LOCALNET_HOME=%s\n" "$(XIAN_MALACHITE_LOCALNET_HOME)"
	@printf "XIAN_MALACHITE_NODE_HOME=%s\n" "$(XIAN_MALACHITE_NODE_HOME)"

prepare-dirs:
	mkdir -p "$(XIAN_CONTRACTS_DIR)"

validate:
	./scripts/validate-stack.sh

release-safety:
	./scripts/release-safety.sh

# Dev-only contracting commands
dev-contracting-shell: dev-contracting-up

dev-contracting-up: prepare-dirs
	$(CONTRACTING_COMPOSE) up -d
	$(CONTRACTING_COMPOSE) exec contracting /bin/bash

dev-contracting-build: prepare-dirs
	$(CONTRACTING_COMPOSE) build

dev-contracting-down:
	$(CONTRACTING_COMPOSE) down


# Native development. Signed deployments use xian-deploy.
XIAN_MALACHITE_LOCALNET_HOME ?= $(STACK_DIR)/.malachite-localnet
XIAN_MALACHITE_NODE_HOME ?= $(STACK_DIR)/.malachite-node
LOCALNET_PORT_OFFSET ?= 0
LOCALNET_GENESIS_PROFILE ?= standard
LOCALNET_LOG_NODE ?= 0
LOCALNET_LOG_LINES ?= 50
MALACHITE_BACKEND = python3 ./scripts/backend.py
MALACHITE_REPO_ARGS = --abci-dir "$(XIAN_ABCI_DIR)" --configs-dir "$(XIAN_CONFIGS_DIR)"
MALACHITE_NODE_BIN = $(abspath $(if $(CARGO_TARGET_DIR),$(CARGO_TARGET_DIR),$(XIAN_ABCI_DIR)/malachite-node/target))/release/xian-malachite

.PHONY: abci-build validator-build validator-operator validator-e2e node-init node-start node-status node-stop \
        localnet-init localnet-build localnet-up localnet-down localnet-status localnet-logs

localnet-build:
	cargo build --locked --release --manifest-path "$(XIAN_ABCI_DIR)/malachite-node/Cargo.toml"
	uv sync --locked --project "$(XIAN_ABCI_DIR)" --python "$(XIAN_STACK_PYTHON)"

localnet-init:
	$(MALACHITE_BACKEND) malachite-localnet-init --home "$(XIAN_MALACHITE_LOCALNET_HOME)" \
		$(MALACHITE_REPO_ARGS) --nodes $(LOCALNET_NODES) --port-offset $(LOCALNET_PORT_OFFSET) \
		--genesis-profile "$(LOCALNET_GENESIS_PROFILE)"

localnet-up:
	$(MALACHITE_BACKEND) malachite-localnet-start --home "$(XIAN_MALACHITE_LOCALNET_HOME)" --abci-dir "$(XIAN_ABCI_DIR)" $(MALACHITE_INTENTKIT_ARGS)

localnet-down:
	$(MALACHITE_BACKEND) malachite-localnet-stop --home "$(XIAN_MALACHITE_LOCALNET_HOME)"

localnet-status:
	$(MALACHITE_BACKEND) malachite-localnet-status --home "$(XIAN_MALACHITE_LOCALNET_HOME)"

localnet-logs:
	$(MALACHITE_BACKEND) malachite-localnet-logs --home "$(XIAN_MALACHITE_LOCALNET_HOME)" --node $(LOCALNET_LOG_NODE) --lines $(LOCALNET_LOG_LINES)

node-init:
	$(MALACHITE_BACKEND) malachite-localnet-init --home "$(XIAN_MALACHITE_NODE_HOME)" \
		$(MALACHITE_REPO_ARGS) --chain-id xian-malachite-node-1 --nodes 1 --port-offset 100

node-start:
	$(MALACHITE_BACKEND) malachite-localnet-start --home "$(XIAN_MALACHITE_NODE_HOME)" --abci-dir "$(XIAN_ABCI_DIR)" $(MALACHITE_INTENTKIT_ARGS)

node-status:
	$(MALACHITE_BACKEND) malachite-localnet-status --home "$(XIAN_MALACHITE_NODE_HOME)"

node-stop:
	$(MALACHITE_BACKEND) malachite-localnet-stop --home "$(XIAN_MALACHITE_NODE_HOME)"

abci-build:
	docker buildx build --load --target integrated-malachite \
		--build-context "xian-abci=$(XIAN_ABCI_DIR)" --build-context "xian-configs=$(XIAN_CONFIGS_DIR)" \
		--build-context "xian-contracting=$(XIAN_CONTRACTING_DIR)" --build-context "xian-py=$(XIAN_PY_DIR)" \
		-t xian-node-malachite:local -f docker/xian-node.Dockerfile .

validator-build:
	python3 scripts/validator_manifest.py build --image "$(VALIDATOR_IMAGE)" \
		--xian-abci="$(XIAN_ABCI_DIR)" --xian-contracting="$(XIAN_CONTRACTING_DIR)" \
		--dockerfile docker/xian-validator.Dockerfile \
		$(if $(filter 1,$(VALIDATOR_STRICT)),--strict) $(if $(VALIDATOR_MANIFEST),--manifest "$(VALIDATOR_MANIFEST)")

validator-operator: validator-build localnet-build
	uv sync --locked --project "$(XIAN_CLI_DIR)" --python "$(XIAN_STACK_PYTHON)"
	uv run --locked python ./scripts/validator_operator.py --image "$(VALIDATOR_IMAGE)" \
		--cli "$(XIAN_CLI_DIR)/.venv/bin/xian" --node-bin "$(MALACHITE_NODE_BIN)"

validator-e2e: validator-build matrict-localnet-inputs
	uv run --locked python ./scripts/validator_rehearsal.py \
		--image "$(VALIDATOR_IMAGE)" --xian-js-dir "$(XIAN_JS_DIR)"

smoke: localnet-build
	XIAN_MALACHITE_E2E_NODE_BIN="$(MALACHITE_NODE_BIN)" \
		uv run --locked --group dev pytest -q tests/test_malachite_localnet.py::test_native_malachite_relay_and_restart

ifneq ($(filter core full,$(LOCALNET_E2E_SUITE)),)
localnet-e2e: matrict-localnet-inputs
endif

.PHONY: matrict-localnet-inputs
matrict-localnet-inputs:
	XIAN_JS_DIR="$(XIAN_JS_DIR)" ./scripts/prepare-matrict-localnet.sh

localnet-e2e:
	uv run --frozen --project "$(CURDIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-e2e.py \
		$(if $(strip $(LOCALNET_E2E_NODE_BIN)),--malachite-node-bin "$(LOCALNET_E2E_NODE_BIN)") \
		$(if $(strip $(LOCALNET_E2E_NATIVE_APP_BIN)),--malachite-native-app-bin "$(LOCALNET_E2E_NATIVE_APP_BIN)") \
		$(if $(strip $(LOCALNET_E2E_TEST_PROTOCOL_APP_BIN)),--test-protocol-app-bin "$(LOCALNET_E2E_TEST_PROTOCOL_APP_BIN)") \
		--xian-js-dir "$(XIAN_JS_DIR)" \
		--suite "$(LOCALNET_E2E_SUITE)" \
		$(if $(filter 1,$(LOCALNET_E2E_BUILD)),--build,--no-build) \
		--nodes $(LOCALNET_E2E_NODES) \
		--genesis-network "$(LOCALNET_E2E_GENESIS_NETWORK)" \
		--bds-node-index $(LOCALNET_E2E_BDS_NODE_INDEX) \
		$(if $(strip $(LOCALNET_E2E_PORT_OFFSET)),--port-offset "$(LOCALNET_E2E_PORT_OFFSET)") \
		--seed "$(LOCALNET_E2E_SEED)" \
		--log-level "$(LOCALNET_E2E_LOG_LEVEL)" \
		--rpc-timeout-seconds $(LOCALNET_E2E_RPC_TIMEOUT_SECONDS) \
		--state-sample-nodes $(LOCALNET_E2E_STATE_SAMPLE_NODES) \
		--app-hash-window $(LOCALNET_E2E_APP_HASH_WINDOW) \
		--receipt-workers $(LOCALNET_E2E_RECEIPT_WORKERS) \
		--invariant-rounds $(LOCALNET_E2E_INVARIANT_ROUNDS) \
		--periodic-rounds $(LOCALNET_E2E_PERIODIC_ROUNDS) \
		--periodic-interval-seconds $(LOCALNET_E2E_PERIODIC_INTERVAL_SECONDS) \
		--burst-counter-ops $(LOCALNET_E2E_BURST_COUNTER_OPS) \
		--dex-rounds $(LOCALNET_E2E_DEX_ROUNDS) \
		--transfer-fanout-ops $(LOCALNET_E2E_TRANSFER_FANOUT_OPS) \
		--contract-heavy-ops $(LOCALNET_E2E_CONTRACT_HEAVY_OPS) \
		--throughput-wallet-count $(LOCALNET_E2E_THROUGHPUT_WALLET_COUNT) \
		--throughput-submit-workers $(LOCALNET_E2E_THROUGHPUT_SUBMIT_WORKERS) \
		--contract-heavy-rounds $(LOCALNET_E2E_CONTRACT_HEAVY_ROUNDS) \
		--chaos-cycles $(LOCALNET_E2E_CHAOS_CYCLES) \
		--chaos-load-transactions $(LOCALNET_E2E_CHAOS_LOAD_TRANSACTIONS) \
		--soak-duration-seconds $(LOCALNET_E2E_SOAK_DURATION_SECONDS) \
		--soak-batch-size $(LOCALNET_E2E_SOAK_BATCH_SIZE) \
		--soak-progress-interval-seconds $(LOCALNET_E2E_SOAK_PROGRESS_INTERVAL_SECONDS) \
		$(if $(filter 1,$(LOCALNET_E2E_INTENTKIT_X402)),--intentkit-x402,--no-intentkit-x402)

.PHONY: graphql-rehearsal
graphql-rehearsal:
	docker build -f docker/postgraphile.Dockerfile -t xian-postgraphile:rehearsal .
	uv run --frozen --project "$(CURDIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/rehearse-graphql.py \
		$(if $(strip $(LOCALNET_E2E_NODE_BIN)),--malachite-node-bin "$(LOCALNET_E2E_NODE_BIN)") \
		--image xian-postgraphile:rehearsal
