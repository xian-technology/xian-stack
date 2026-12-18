DOCKER_COMPOSE ?= docker compose
STACK_DIR := $(abspath .)

ifeq ($(origin XIAN_STACK_SECRETS_ENV), undefined)
XIAN_STACK_SECRETS_ENV := $(STACK_DIR)/.stack-secrets.env
endif
override XIAN_STACK_SECRETS_ENV := $(value XIAN_STACK_SECRETS_ENV)

# Preserve credential and operator-argument data without Make expansion.
override XIAN_POSTGRAPHILE_PASSWORD := $(value XIAN_POSTGRAPHILE_PASSWORD)
override CONFIGURE_ARGS := $(value CONFIGURE_ARGS)
export CONFIGURE_ARGS
export DOCKER_COMPOSE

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
XIAN_DEX_BUNDLE ?= ../xian-dex/contract-bundle.json
XIAN_DEX_CONTRACTS_DIR ?=
XIAN_DEX_BOOTSTRAP_RPC_URL ?=
XIAN_DEX_BOOTSTRAP_CHAIN_ID ?=
XIAN_DEX_DEPLOYER_PRIVATE_KEY ?=
XIAN_DEX_VALIDATOR_KEY_PATH ?= ./.cometbft/config/priv_validator_key.json
XIAN_STACK_PYTHON ?= 3.14
XIAN_DOCKER_LOG_MAX_FILE_MB ?= 50
XIAN_DOCKER_LOG_MAX_FILES ?= 5
XIAN_APP_LOG_RETENTION_DAYS ?= 7
XIAN_APP_LOG_MAX_FILE_MB ?= 50
XIAN_APP_LOG_MAX_TOTAL_MB ?= 250
XIAN_BDS_ENABLED ?= 0
# Host paths treat an empty value as unset, like stack-env.sh; an empty
# XIAN_BDS_DATA_DIR would otherwise turn cometbft-wipe-bds into `rm -rf /*`.
XIAN_COMETBFT_HOME := $(or $(XIAN_COMETBFT_HOME),./.cometbft)
XIAN_BLOCK_POLICY_MODE ?= periodic
XIAN_BLOCK_POLICY_INTERVAL ?= 5s
# Genesis fee policy inputs (bundle genesis via node-configure, or localnet-init).
# Empty means the paid_metered genesis default; they never reach xian.toml.
XIAN_TX_FEE_MODE ?=
XIAN_MAX_TX_CHI ?=
XIAN_MAX_BLOCK_CHI ?=
XIAN_BDS_DATA_DIR := $(or $(XIAN_BDS_DATA_DIR),./.bds.db)
XIAN_BDS_SNAPSHOT_PATH ?= $(XIAN_COMETBFT_HOME)/snapshots/xian-bds-snapshot.tar.gz
XIAN_BDS_SNAPSHOT_FORCE ?= 0
XIAN_BDS_SNAPSHOT_CLEAR_SPOOL ?= 0
XIAN_STACK_DISK_FREE_WARN_BYTES ?= 10737418240
XIAN_CONTRACTS_DIR := $(or $(XIAN_CONTRACTS_DIR),./contracts)
XIAN_COMETBFT_VERSION ?= 0.40.0
XIAN_S6_OVERLAY_VERSION ?= 3.2.3.0
XIAN_S6_VERBOSITY ?= 1
XIAN_NODE_IMAGE_MODE ?= local_build
XIAN_NODE_INTEGRATED_IMAGE ?= xian-node-integrated:local
XIAN_PUBLIC_RPC_ENABLED ?= 0
XIAN_PUBLIC_QUERY_ENABLED ?= 0
XIAN_PUBLIC_METRICS_ENABLED ?= 0
XIAN_PUBLIC_MONITORING_ENABLED ?= 0
XIAN_MONITORING_PUBLIC_AUTH_CONFIRMED ?= 0
XIAN_REQUIRE_DIGEST_PINNED_THIRD_PARTY_IMAGES ?= 0
XIAN_COMETBFT_RPC_HOST ?= 127.0.0.1
XIAN_COMETBFT_RPC_PORT ?= 26657
XIAN_COMETBFT_P2P_HOST ?= 0.0.0.0
XIAN_COMETBFT_P2P_PORT ?= 26656
XIAN_COMETBFT_METRICS_HOST ?= 127.0.0.1
XIAN_COMETBFT_METRICS_PORT ?= 26660
XIAN_APP_METRICS_ENABLED ?= 1
XIAN_APP_METRICS_HOST ?= 127.0.0.1
XIAN_APP_METRICS_PORT ?= 9108
XIAN_APP_METRICS_BDS_REFRESH_SECONDS ?= 5.0
XIAN_PERF_ENABLED ?= 1
XIAN_PERF_RECENT_BLOCKS ?= 64
XIAN_POSTGRES_IMAGE ?= postgres:18.7
XIAN_PROMETHEUS_IMAGE ?= prom/prometheus:v3.12.0
XIAN_PROMETHEUS_CONFIG ?= ./monitoring/prometheus/integrated.yml
XIAN_PROMETHEUS_HOST ?= 127.0.0.1
XIAN_PROMETHEUS_PORT ?= 9090
XIAN_GRAFANA_IMAGE ?= grafana/grafana:12.4.5
XIAN_NODE_EXPORTER_IMAGE ?= prom/node-exporter:v1.12.1
XIAN_GRAFANA_HOST ?= 127.0.0.1
XIAN_GRAFANA_PORT ?= 3000
XIAN_DOCKER_ABCI_MEMORY_LIMIT ?= 2048m
XIAN_DOCKER_ABCI_MEMORY_RESERVATION ?= 1024m
XIAN_DOCKER_ABCI_MEMORY_SWAP ?= 2048m
XIAN_DOCKER_ABCI_PIDS_LIMIT ?= 512
XIAN_DOCKER_ABCI_NOFILE_SOFT ?= 65536
XIAN_DOCKER_ABCI_NOFILE_HARD ?= 65536
XIAN_DOCKER_DASHBOARD_MEMORY_LIMIT ?= 512m
XIAN_DOCKER_DASHBOARD_MEMORY_RESERVATION ?= 256m
XIAN_DOCKER_DASHBOARD_MEMORY_SWAP ?= 512m
XIAN_DOCKER_DASHBOARD_PIDS_LIMIT ?= 256
XIAN_DOCKER_DASHBOARD_NOFILE_SOFT ?= 65536
XIAN_DOCKER_DASHBOARD_NOFILE_HARD ?= 65536
XIAN_DASHBOARD_ENABLED ?= 0
XIAN_DASHBOARD_HOST ?= 127.0.0.1
XIAN_DASHBOARD_PORT ?= 8080
XIAN_DOCKER_POSTGRES_MEMORY_LIMIT ?= 1024m
XIAN_DOCKER_POSTGRES_MEMORY_RESERVATION ?= 512m
XIAN_DOCKER_POSTGRES_MEMORY_SWAP ?= 1024m
XIAN_DOCKER_POSTGRES_PIDS_LIMIT ?= 256
XIAN_DOCKER_POSTGRES_NOFILE_SOFT ?= 65536
XIAN_DOCKER_POSTGRES_NOFILE_HARD ?= 65536
XIAN_DOCKER_POSTGRAPHILE_MEMORY_LIMIT ?= 768m
XIAN_DOCKER_POSTGRAPHILE_MEMORY_RESERVATION ?= 256m
XIAN_DOCKER_POSTGRAPHILE_MEMORY_SWAP ?= 768m
XIAN_DOCKER_POSTGRAPHILE_PIDS_LIMIT ?= 256
XIAN_DOCKER_POSTGRAPHILE_NOFILE_SOFT ?= 65536
XIAN_DOCKER_POSTGRAPHILE_NOFILE_HARD ?= 65536
XIAN_POSTGRAPHILE_USER ?= xian_graphql
XIAN_POSTGRAPHILE_HOST ?= 127.0.0.1
XIAN_POSTGRAPHILE_PORT ?= 5000
XIAN_POSTGRAPHILE_GENESIS_SHA256 ?=
XIAN_POSTGRAPHILE_STATEMENT_TIMEOUT_MS ?= 10000
XIAN_POSTGRAPHILE_BODY_SIZE_LIMIT_BYTES ?= 1048576
XIAN_POSTGRAPHILE_DISABLE_DEFAULT_MUTATIONS ?= 1
XIAN_POSTGRAPHILE_SIMPLE_COLLECTIONS ?= omit
XIAN_POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS ?= 60
XIAN_POSTGRAPHILE_REQUIRED_TABLES ?= addresses,bds_meta,blocks,contracts,dex_markets,dex_trades,events,rewards,state,state_changes,state_patches,transactions
XIAN_LOCALNET_GENESIS_NETWORK ?= local
XIAN_LOCALNET_PROFILE ?= default
XIAN_LOCALNET_BLOCK_POLICY_MODE ?=
XIAN_LOCALNET_BLOCK_POLICY_INTERVAL ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_PROPOSE ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_PROPOSE_DELTA ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_PREVOTE ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_PREVOTE_DELTA ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_PRECOMMIT ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_PRECOMMIT_DELTA ?=
XIAN_LOCALNET_CONSENSUS_TIMEOUT_COMMIT ?=
XIAN_LOCALNET_SKIP_TIMEOUT_COMMIT ?=
XIAN_LOCALNET_NODE_MEMORY_LIMIT ?= 1536m
XIAN_LOCALNET_NODE_MEMORY_RESERVATION ?= 1024m
XIAN_LOCALNET_NODE_MEMORY_SWAP ?= 1536m
XIAN_LOCALNET_NODE_PIDS_LIMIT ?= 512
XIAN_LOCALNET_NODE_NOFILE_SOFT ?= 65536
XIAN_LOCALNET_NODE_NOFILE_HARD ?= 65536
XIAN_LOCALNET_ABCI_MEMORY_LIMIT ?= 1024m
XIAN_LOCALNET_ABCI_MEMORY_RESERVATION ?= 768m
XIAN_LOCALNET_ABCI_MEMORY_SWAP ?= 1024m
XIAN_LOCALNET_ABCI_PIDS_LIMIT ?= 384
XIAN_LOCALNET_ABCI_NOFILE_SOFT ?= 65536
XIAN_LOCALNET_ABCI_NOFILE_HARD ?= 65536
XIAN_LOCALNET_COMETBFT_MEMORY_LIMIT ?= 512m
XIAN_LOCALNET_COMETBFT_MEMORY_RESERVATION ?= 256m
XIAN_LOCALNET_COMETBFT_MEMORY_SWAP ?= 512m
XIAN_LOCALNET_COMETBFT_PIDS_LIMIT ?= 256
XIAN_LOCALNET_COMETBFT_NOFILE_SOFT ?= 65536
XIAN_LOCALNET_COMETBFT_NOFILE_HARD ?= 65536

export XIAN_CLI_DIR := $(abspath $(XIAN_CLI_DIR))
export XIAN_ABCI_DIR := $(abspath $(XIAN_ABCI_DIR))
export XIAN_CONFIGS_DIR := $(abspath $(XIAN_CONFIGS_DIR))
export XIAN_CONTRACTING_DIR := $(abspath $(XIAN_CONTRACTING_DIR))
export XIAN_INTENTKIT_DIR := $(abspath $(XIAN_INTENTKIT_DIR))
export XIAN_PY_DIR := $(abspath $(XIAN_PY_DIR))
export XIAN_DEX_BUNDLE := $(abspath $(XIAN_DEX_BUNDLE))
export XIAN_DEX_CONTRACTS_DIR := $(if $(XIAN_DEX_CONTRACTS_DIR),$(abspath $(XIAN_DEX_CONTRACTS_DIR)),)
export XIAN_DEX_DEPLOYER_PRIVATE_KEY := $(XIAN_DEX_DEPLOYER_PRIVATE_KEY)
export XIAN_DEX_VALIDATOR_KEY_PATH := $(abspath $(XIAN_DEX_VALIDATOR_KEY_PATH))
export XIAN_STACK_SECRETS_ENV
export XIAN_DOCKER_LOG_MAX_FILE_MB := $(XIAN_DOCKER_LOG_MAX_FILE_MB)
export XIAN_DOCKER_LOG_MAX_FILES := $(XIAN_DOCKER_LOG_MAX_FILES)
export XIAN_BDS_ENABLED := $(XIAN_BDS_ENABLED)
export XIAN_COMETBFT_HOME := $(abspath $(XIAN_COMETBFT_HOME))
export XIAN_TX_FEE_MODE := $(XIAN_TX_FEE_MODE)
export XIAN_MAX_TX_CHI := $(XIAN_MAX_TX_CHI)
export XIAN_MAX_BLOCK_CHI := $(XIAN_MAX_BLOCK_CHI)
export XIAN_BDS_DATA_DIR := $(abspath $(XIAN_BDS_DATA_DIR))
export XIAN_BDS_SNAPSHOT_PATH := $(abspath $(XIAN_BDS_SNAPSHOT_PATH))
export XIAN_BDS_SNAPSHOT_FORCE := $(XIAN_BDS_SNAPSHOT_FORCE)
export XIAN_BDS_SNAPSHOT_CLEAR_SPOOL := $(XIAN_BDS_SNAPSHOT_CLEAR_SPOOL)
export XIAN_STACK_DISK_FREE_WARN_BYTES := $(XIAN_STACK_DISK_FREE_WARN_BYTES)
export XIAN_CONTRACTS_DIR := $(abspath $(XIAN_CONTRACTS_DIR))
export XIAN_COMETBFT_VERSION := $(XIAN_COMETBFT_VERSION)
export XIAN_S6_OVERLAY_VERSION := $(XIAN_S6_OVERLAY_VERSION)
export XIAN_S6_VERBOSITY := $(XIAN_S6_VERBOSITY)
export XIAN_NODE_IMAGE_MODE := $(XIAN_NODE_IMAGE_MODE)
export XIAN_NODE_INTEGRATED_IMAGE := $(XIAN_NODE_INTEGRATED_IMAGE)
export XIAN_PUBLIC_RPC_ENABLED := $(XIAN_PUBLIC_RPC_ENABLED)
export XIAN_PUBLIC_QUERY_ENABLED := $(XIAN_PUBLIC_QUERY_ENABLED)
export XIAN_PUBLIC_METRICS_ENABLED := $(XIAN_PUBLIC_METRICS_ENABLED)
export XIAN_PUBLIC_MONITORING_ENABLED := $(XIAN_PUBLIC_MONITORING_ENABLED)
export XIAN_MONITORING_PUBLIC_AUTH_CONFIRMED := $(XIAN_MONITORING_PUBLIC_AUTH_CONFIRMED)
export XIAN_REQUIRE_DIGEST_PINNED_THIRD_PARTY_IMAGES := $(XIAN_REQUIRE_DIGEST_PINNED_THIRD_PARTY_IMAGES)
export XIAN_COMETBFT_RPC_HOST := $(XIAN_COMETBFT_RPC_HOST)
export XIAN_COMETBFT_RPC_PORT := $(XIAN_COMETBFT_RPC_PORT)
export XIAN_COMETBFT_P2P_HOST := $(XIAN_COMETBFT_P2P_HOST)
export XIAN_COMETBFT_P2P_PORT := $(XIAN_COMETBFT_P2P_PORT)
export XIAN_COMETBFT_METRICS_HOST := $(XIAN_COMETBFT_METRICS_HOST)
export XIAN_COMETBFT_METRICS_PORT := $(XIAN_COMETBFT_METRICS_PORT)
export XIAN_APP_METRICS_ENABLED := $(XIAN_APP_METRICS_ENABLED)
export XIAN_APP_METRICS_HOST := $(XIAN_APP_METRICS_HOST)
export XIAN_APP_METRICS_PORT := $(XIAN_APP_METRICS_PORT)
export XIAN_APP_METRICS_BDS_REFRESH_SECONDS := $(XIAN_APP_METRICS_BDS_REFRESH_SECONDS)
export XIAN_PERF_ENABLED := $(XIAN_PERF_ENABLED)
export XIAN_PERF_RECENT_BLOCKS := $(XIAN_PERF_RECENT_BLOCKS)
export XIAN_POSTGRES_IMAGE := $(XIAN_POSTGRES_IMAGE)
export XIAN_PROMETHEUS_IMAGE := $(XIAN_PROMETHEUS_IMAGE)
export XIAN_PROMETHEUS_CONFIG := $(XIAN_PROMETHEUS_CONFIG)
export XIAN_PROMETHEUS_HOST := $(XIAN_PROMETHEUS_HOST)
export XIAN_PROMETHEUS_PORT := $(XIAN_PROMETHEUS_PORT)
export XIAN_GRAFANA_IMAGE := $(XIAN_GRAFANA_IMAGE)
export XIAN_NODE_EXPORTER_IMAGE := $(XIAN_NODE_EXPORTER_IMAGE)
export XIAN_GRAFANA_HOST := $(XIAN_GRAFANA_HOST)
export XIAN_GRAFANA_PORT := $(XIAN_GRAFANA_PORT)
export XIAN_DOCKER_ABCI_MEMORY_LIMIT := $(XIAN_DOCKER_ABCI_MEMORY_LIMIT)
export XIAN_DOCKER_ABCI_MEMORY_RESERVATION := $(XIAN_DOCKER_ABCI_MEMORY_RESERVATION)
export XIAN_DOCKER_ABCI_MEMORY_SWAP := $(XIAN_DOCKER_ABCI_MEMORY_SWAP)
export XIAN_DOCKER_ABCI_PIDS_LIMIT := $(XIAN_DOCKER_ABCI_PIDS_LIMIT)
export XIAN_DOCKER_ABCI_NOFILE_SOFT := $(XIAN_DOCKER_ABCI_NOFILE_SOFT)
export XIAN_DOCKER_ABCI_NOFILE_HARD := $(XIAN_DOCKER_ABCI_NOFILE_HARD)
export XIAN_DOCKER_DASHBOARD_MEMORY_LIMIT := $(XIAN_DOCKER_DASHBOARD_MEMORY_LIMIT)
export XIAN_DOCKER_DASHBOARD_MEMORY_RESERVATION := $(XIAN_DOCKER_DASHBOARD_MEMORY_RESERVATION)
export XIAN_DOCKER_DASHBOARD_MEMORY_SWAP := $(XIAN_DOCKER_DASHBOARD_MEMORY_SWAP)
export XIAN_DOCKER_DASHBOARD_PIDS_LIMIT := $(XIAN_DOCKER_DASHBOARD_PIDS_LIMIT)
export XIAN_DOCKER_DASHBOARD_NOFILE_SOFT := $(XIAN_DOCKER_DASHBOARD_NOFILE_SOFT)
export XIAN_DOCKER_DASHBOARD_NOFILE_HARD := $(XIAN_DOCKER_DASHBOARD_NOFILE_HARD)
export XIAN_DASHBOARD_ENABLED := $(XIAN_DASHBOARD_ENABLED)
export XIAN_DASHBOARD_HOST := $(XIAN_DASHBOARD_HOST)
export XIAN_DASHBOARD_PORT := $(XIAN_DASHBOARD_PORT)
export XIAN_DOCKER_POSTGRES_MEMORY_LIMIT := $(XIAN_DOCKER_POSTGRES_MEMORY_LIMIT)
export XIAN_DOCKER_POSTGRES_MEMORY_RESERVATION := $(XIAN_DOCKER_POSTGRES_MEMORY_RESERVATION)
export XIAN_DOCKER_POSTGRES_MEMORY_SWAP := $(XIAN_DOCKER_POSTGRES_MEMORY_SWAP)
export XIAN_DOCKER_POSTGRES_PIDS_LIMIT := $(XIAN_DOCKER_POSTGRES_PIDS_LIMIT)
export XIAN_DOCKER_POSTGRES_NOFILE_SOFT := $(XIAN_DOCKER_POSTGRES_NOFILE_SOFT)
export XIAN_DOCKER_POSTGRES_NOFILE_HARD := $(XIAN_DOCKER_POSTGRES_NOFILE_HARD)
export XIAN_DOCKER_POSTGRAPHILE_MEMORY_LIMIT := $(XIAN_DOCKER_POSTGRAPHILE_MEMORY_LIMIT)
export XIAN_DOCKER_POSTGRAPHILE_MEMORY_RESERVATION := $(XIAN_DOCKER_POSTGRAPHILE_MEMORY_RESERVATION)
export XIAN_DOCKER_POSTGRAPHILE_MEMORY_SWAP := $(XIAN_DOCKER_POSTGRAPHILE_MEMORY_SWAP)
export XIAN_DOCKER_POSTGRAPHILE_PIDS_LIMIT := $(XIAN_DOCKER_POSTGRAPHILE_PIDS_LIMIT)
export XIAN_DOCKER_POSTGRAPHILE_NOFILE_SOFT := $(XIAN_DOCKER_POSTGRAPHILE_NOFILE_SOFT)
export XIAN_DOCKER_POSTGRAPHILE_NOFILE_HARD := $(XIAN_DOCKER_POSTGRAPHILE_NOFILE_HARD)
export XIAN_POSTGRAPHILE_USER := $(XIAN_POSTGRAPHILE_USER)
export XIAN_POSTGRAPHILE_PASSWORD
export XIAN_POSTGRAPHILE_HOST := $(XIAN_POSTGRAPHILE_HOST)
export XIAN_POSTGRAPHILE_PORT := $(XIAN_POSTGRAPHILE_PORT)
export XIAN_POSTGRAPHILE_GENESIS_SHA256 := $(XIAN_POSTGRAPHILE_GENESIS_SHA256)
export XIAN_POSTGRAPHILE_STATEMENT_TIMEOUT_MS := $(XIAN_POSTGRAPHILE_STATEMENT_TIMEOUT_MS)
export XIAN_POSTGRAPHILE_BODY_SIZE_LIMIT_BYTES := $(XIAN_POSTGRAPHILE_BODY_SIZE_LIMIT_BYTES)
export XIAN_POSTGRAPHILE_DISABLE_DEFAULT_MUTATIONS := $(XIAN_POSTGRAPHILE_DISABLE_DEFAULT_MUTATIONS)
export XIAN_POSTGRAPHILE_SIMPLE_COLLECTIONS := $(XIAN_POSTGRAPHILE_SIMPLE_COLLECTIONS)
export XIAN_POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS := $(XIAN_POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS)
export XIAN_POSTGRAPHILE_REQUIRED_TABLES := $(XIAN_POSTGRAPHILE_REQUIRED_TABLES)
export XIAN_LOCALNET_PROFILE := $(XIAN_LOCALNET_PROFILE)
export XIAN_LOCALNET_BLOCK_POLICY_MODE := $(XIAN_LOCALNET_BLOCK_POLICY_MODE)
export XIAN_LOCALNET_BLOCK_POLICY_INTERVAL := $(XIAN_LOCALNET_BLOCK_POLICY_INTERVAL)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_PROPOSE := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_PROPOSE)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_PROPOSE_DELTA := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_PROPOSE_DELTA)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_PREVOTE := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_PREVOTE)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_PREVOTE_DELTA := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_PREVOTE_DELTA)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_PRECOMMIT := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_PRECOMMIT)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_PRECOMMIT_DELTA := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_PRECOMMIT_DELTA)
export XIAN_LOCALNET_CONSENSUS_TIMEOUT_COMMIT := $(XIAN_LOCALNET_CONSENSUS_TIMEOUT_COMMIT)
export XIAN_LOCALNET_SKIP_TIMEOUT_COMMIT := $(XIAN_LOCALNET_SKIP_TIMEOUT_COMMIT)
export XIAN_LOCALNET_NODE_MEMORY_LIMIT := $(XIAN_LOCALNET_NODE_MEMORY_LIMIT)
export XIAN_LOCALNET_NODE_MEMORY_RESERVATION := $(XIAN_LOCALNET_NODE_MEMORY_RESERVATION)
export XIAN_LOCALNET_NODE_MEMORY_SWAP := $(XIAN_LOCALNET_NODE_MEMORY_SWAP)
export XIAN_LOCALNET_NODE_PIDS_LIMIT := $(XIAN_LOCALNET_NODE_PIDS_LIMIT)
export XIAN_LOCALNET_NODE_NOFILE_SOFT := $(XIAN_LOCALNET_NODE_NOFILE_SOFT)
export XIAN_LOCALNET_NODE_NOFILE_HARD := $(XIAN_LOCALNET_NODE_NOFILE_HARD)
export XIAN_LOCALNET_ABCI_MEMORY_LIMIT := $(XIAN_LOCALNET_ABCI_MEMORY_LIMIT)
export XIAN_LOCALNET_ABCI_MEMORY_RESERVATION := $(XIAN_LOCALNET_ABCI_MEMORY_RESERVATION)
export XIAN_LOCALNET_ABCI_MEMORY_SWAP := $(XIAN_LOCALNET_ABCI_MEMORY_SWAP)
export XIAN_LOCALNET_ABCI_PIDS_LIMIT := $(XIAN_LOCALNET_ABCI_PIDS_LIMIT)
export XIAN_LOCALNET_ABCI_NOFILE_SOFT := $(XIAN_LOCALNET_ABCI_NOFILE_SOFT)
export XIAN_LOCALNET_ABCI_NOFILE_HARD := $(XIAN_LOCALNET_ABCI_NOFILE_HARD)
export XIAN_LOCALNET_COMETBFT_MEMORY_LIMIT := $(XIAN_LOCALNET_COMETBFT_MEMORY_LIMIT)
export XIAN_LOCALNET_COMETBFT_MEMORY_RESERVATION := $(XIAN_LOCALNET_COMETBFT_MEMORY_RESERVATION)
export XIAN_LOCALNET_COMETBFT_MEMORY_SWAP := $(XIAN_LOCALNET_COMETBFT_MEMORY_SWAP)
export XIAN_LOCALNET_COMETBFT_PIDS_LIMIT := $(XIAN_LOCALNET_COMETBFT_PIDS_LIMIT)
export XIAN_LOCALNET_COMETBFT_NOFILE_SOFT := $(XIAN_LOCALNET_COMETBFT_NOFILE_SOFT)
export XIAN_LOCALNET_COMETBFT_NOFILE_HARD := $(XIAN_LOCALNET_COMETBFT_NOFILE_HARD)
export XIAN_APP_LOG_RETENTION_DAYS XIAN_APP_LOG_MAX_FILE_MB XIAN_APP_LOG_MAX_TOTAL_MB
export XIAN_BLOCK_POLICY_MODE XIAN_BLOCK_POLICY_INTERVAL

STACK_COMPOSE = python3 ./scripts/stack_credentials.py -- $(DOCKER_COMPOSE)
ABCI_COMPOSE = $(STACK_COMPOSE) --profile integrated -f docker-compose-abci.yml
ABCI_BDS_COMPOSE = $(STACK_COMPOSE) --profile integrated -f docker-compose-abci.yml -f docker-compose-abci-bds.yml
ABCI_DEV_COMPOSE = $(STACK_COMPOSE) -f docker-compose-abci-dev.yml -f docker-compose-abci-bds.yml
CONTRACTING_COMPOSE = $(STACK_COMPOSE) -f docker-compose-contracting.yml
LOCALNET_COMPOSE = $(STACK_COMPOSE) -f docker-compose-localnet.yml
NODE_UP_BUILD_FLAG = $(if $(filter registry,$(XIAN_NODE_IMAGE_MODE)),--no-build,)
DASHBOARD_UP_BUILD_FLAG = $(if $(filter registry,$(XIAN_NODE_IMAGE_MODE)),--no-build,--build)

define maybe_pull_integrated
	@if [ "$(XIAN_NODE_IMAGE_MODE)" = "registry" ]; then \
		$(1) pull $(2); \
	fi
endef

define maybe_build_postgraphile
	@if [ "$(XIAN_NODE_IMAGE_MODE)" = "registry" ]; then \
		$(1) build postgraphile; \
	fi
endef

LOCALNET_NODES ?= 4
LOCALNET_VALIDATOR_KEY_TYPE ?= ed25519
LOCALNET_BUILD_SERVICE ?= node-0
LOCALNET_MEMWATCH_MINUTES ?= 10
LOCALNET_LEAK_HUNT_MINUTES ?= 10
LOCALNET_COUNTER_OPS ?= 180
LOCALNET_DEX_ROUNDS ?= 6
LOCALNET_THROUGHPUT_OPS ?= 12000
LOCALNET_WORKLOAD_WALLET_COUNT ?= 64
LOCALNET_SUBMIT_WORKERS ?= 128
LOCALNET_BROADCAST_MODE ?= checktx
LOCALNET_RECEIPT_TIMEOUT_SECONDS ?= 45
LOCALNET_HEAVY_ROUNDS ?= 64
LOCALNET_STATE_SAMPLE_NODES ?= 2
LOCALNET_APP_HASH_WINDOW ?= 3
LOCALNET_WORKLOAD_SEED ?= xian-localnet-workload-v1
LOCALNET_WORKLOAD_SCENARIO ?= counter_basic
LOCALNET_RECEIPT_RESOLUTION ?= serial
LOCALNET_RECEIPT_WORKERS ?= 16
LOCALNET_WORKLOAD_MEASURE_MEMORY ?= 1
LOCALNET_DEX_DEPLOY_HELPER ?= 1
LOCALNET_DEX_SEED_DEMO_POOL ?= 1
LOCALNET_DEX_TOP_UP_LIQUIDITY ?= 0
LOCALNET_DEX_EMIT_TEST_SWAP ?= 0
LOCALNET_DEX_DEMO_TOKEN_CONTRACT ?= con_dex_demo_token
LOCALNET_DEX_DEMO_LP_CONTRACT ?= con_dex_demo_lp
LOCALNET_DEX_DEMO_TOKEN_NAME ?= Xian DEX Demo Token
LOCALNET_DEX_DEMO_TOKEN_SYMBOL ?= XDT
LOCALNET_DEX_DEMO_TOKEN_SUPPLY ?= 1000000
LOCALNET_DEX_DEMO_TOKEN_PRECISION ?= 8
LOCALNET_DEX_LIQUIDITY_CURRENCY_AMOUNT ?= 10000
LOCALNET_DEX_LIQUIDITY_DEMO_TOKEN_AMOUNT ?= 10000
LOCALNET_DEX_TEST_SWAP_AMOUNT ?= 10
LOCALNET_TPS_BENCH_NODES ?= 5
LOCALNET_TPS_BENCH_PORT_OFFSET ?= 1000
LOCALNET_TPS_BENCH_PROFILE ?= throughput
LOCALNET_TPS_BENCH_SCENARIO ?= both
LOCALNET_TPS_BENCH_OPS ?= 4000 8000 12000 16000
LOCALNET_TPS_BENCH_WALLET_COUNT ?= 64
LOCALNET_TPS_BENCH_SUBMIT_WORKERS ?= 128
LOCALNET_TPS_BENCH_RECEIPT_WORKERS ?= 128
LOCALNET_TPS_BENCH_RECEIPT_TIMEOUT_SECONDS ?= 90
LOCALNET_TPS_BENCH_HEAVY_ROUNDS ?= 64
LOCALNET_TPS_BENCH_ARGS ?=
LOCALNET_E2E_BOOTSTRAP ?= 1
LOCALNET_E2E_ENGINE ?= malachite
LOCALNET_E2E_NODE_BIN ?=
LOCALNET_E2E_BUILD ?= 1
LOCALNET_E2E_NODES ?= 5
LOCALNET_E2E_GENESIS_NETWORK ?= local
LOCALNET_E2E_BDS_NODE_INDEX ?= 0
XIAN_BDS_SNAPSHOT_CONTAINER_PATH = $(patsubst $(abspath $(XIAN_COMETBFT_HOME))%,/root/.cometbft%,$(abspath $(XIAN_BDS_SNAPSHOT_PATH)))
LOCALNET_E2E_PORT_OFFSET ?= 1000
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
LOCALNET_PROTOCOL_SAFETY_BOOTSTRAP ?= 1
LOCALNET_PROTOCOL_SAFETY_BUILD ?= 0
LOCALNET_PROTOCOL_SAFETY_NODES ?= 5
LOCALNET_PROTOCOL_SAFETY_PORT_OFFSET ?= 1000
LOCALNET_PROTOCOL_SAFETY_SEED ?= xian-localnet-testnet-protocol-safety-v1
LOCALNET_PROTOCOL_SAFETY_LOG_LEVEL ?= INFO
LOCALNET_PROTOCOL_SAFETY_RPC_TIMEOUT_SECONDS ?= 180
LOCALNET_PROTOCOL_SAFETY_GENESIS_NETWORK ?= local

.DEFAULT_GOAL := help

.PHONY: help print-env validate release-safety smoke cometbft-smoke cometbft-smoke-cli guard-stack-security prepare-dirs \
	dev-contracting-shell dev-contracting-up dev-contracting-build dev-contracting-down \
	cometbft-dev-abci-build cometbft-dev-abci-up cometbft-dev-abci-down cometbft-dev-abci-shell \
	cometbft-abci-build cometbft-abci-up cometbft-abci-down cometbft-dev-base-abci-shell \
	cometbft-dashboard-build cometbft-dashboard-up cometbft-dashboard-down cometbft-dashboard-bds-up cometbft-dashboard-bds-down \
	cometbft-monitoring-up cometbft-monitoring-down cometbft-monitoring-bds-up cometbft-monitoring-bds-down \
	cometbft-abci-bds-build cometbft-abci-bds-up cometbft-abci-bds-down cometbft-dev-bds-abci-shell \
	cometbft-wipe-bds cometbft-node-wipe cometbft-node-wipe-all cometbft-node-reset \
	cometbft-node-stop cometbft-node-start cometbft-node-start-bds cometbft-node-init cometbft-node-configure cometbft-node-id \
	cometbft-node-status cometbft-bds-postgres-up cometbft-bds-snapshot-export cometbft-bds-snapshot-import \
	cometbft-storage-report \
	cometbft-localnet-init cometbft-localnet-build cometbft-localnet-up cometbft-localnet-down cometbft-localnet-status \
	cometbft-localnet-workload cometbft-localnet-memwatch cometbft-localnet-leak-hunt localnet-e2e cometbft-localnet-node-report cometbft-localnet-vm-tps-bench cometbft-localnet-protocol-safety \
	cometbft-localnet-clean cometbft-localnet-logs cometbft-localnet-shell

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
		'  abci-build          Build the local, unsigned Malachite node image' \
		'  validate            Validate the release recipe and repository wiring' \
		'  smoke               Exercise native transaction relay and restart' \
		'  release-safety      Run the release qualification suite' \
		'  print-env           Show workspace and historical Compose settings' \
		'Historical CometBFT operations use explicit cometbft- targets.'

print-env:
	@printf "XIAN_CLI_DIR=%s\n" "$(XIAN_CLI_DIR)"
	@printf "XIAN_ABCI_DIR=%s\n" "$(XIAN_ABCI_DIR)"
	@printf "XIAN_CONFIGS_DIR=%s\n" "$(XIAN_CONFIGS_DIR)"
	@printf "XIAN_CONTRACTING_DIR=%s\n" "$(XIAN_CONTRACTING_DIR)"
	@printf "XIAN_PY_DIR=%s\n" "$(XIAN_PY_DIR)"
	@printf "XIAN_STACK_SECRETS_ENV=%s\n" "$${XIAN_STACK_SECRETS_ENV}"
	@printf "XIAN_BDS_ENABLED=%s\n" "$(XIAN_BDS_ENABLED)"
	@printf "XIAN_COMETBFT_HOME=%s\n" "$(XIAN_COMETBFT_HOME)"
	@printf "XIAN_BLOCK_POLICY_MODE=%s\n" "$(XIAN_BLOCK_POLICY_MODE)"
	@printf "XIAN_BLOCK_POLICY_INTERVAL=%s\n" "$(XIAN_BLOCK_POLICY_INTERVAL)"
	@printf "XIAN_TX_FEE_MODE=%s\n" "$(XIAN_TX_FEE_MODE)"
	@printf "XIAN_MAX_TX_CHI=%s\n" "$(XIAN_MAX_TX_CHI)"
	@printf "XIAN_MAX_BLOCK_CHI=%s\n" "$(XIAN_MAX_BLOCK_CHI)"
	@printf "XIAN_BDS_DATA_DIR=%s\n" "$(XIAN_BDS_DATA_DIR)"
	@printf "XIAN_BDS_SNAPSHOT_PATH=%s\n" "$(XIAN_BDS_SNAPSHOT_PATH)"
	@printf "XIAN_BDS_SNAPSHOT_FORCE=%s\n" "$(XIAN_BDS_SNAPSHOT_FORCE)"
	@printf "XIAN_BDS_SNAPSHOT_CLEAR_SPOOL=%s\n" "$(XIAN_BDS_SNAPSHOT_CLEAR_SPOOL)"
	@printf "XIAN_STACK_DISK_FREE_WARN_BYTES=%s\n" "$(XIAN_STACK_DISK_FREE_WARN_BYTES)"
	@printf "XIAN_CONTRACTS_DIR=%s\n" "$(XIAN_CONTRACTS_DIR)"
	@printf "XIAN_COMETBFT_VERSION=%s\n" "$(XIAN_COMETBFT_VERSION)"
	@printf "XIAN_S6_OVERLAY_VERSION=%s\n" "$(XIAN_S6_OVERLAY_VERSION)"
	@printf "XIAN_S6_VERBOSITY=%s\n" "$(XIAN_S6_VERBOSITY)"
	@printf "XIAN_NODE_IMAGE_MODE=%s\n" "$(XIAN_NODE_IMAGE_MODE)"
	@printf "XIAN_NODE_INTEGRATED_IMAGE=%s\n" "$(XIAN_NODE_INTEGRATED_IMAGE)"
	@printf "XIAN_PUBLIC_RPC_ENABLED=%s\n" "$(XIAN_PUBLIC_RPC_ENABLED)"
	@printf "XIAN_PUBLIC_QUERY_ENABLED=%s\n" "$(XIAN_PUBLIC_QUERY_ENABLED)"
	@printf "XIAN_PUBLIC_METRICS_ENABLED=%s\n" "$(XIAN_PUBLIC_METRICS_ENABLED)"
	@printf "XIAN_PUBLIC_MONITORING_ENABLED=%s\n" "$(XIAN_PUBLIC_MONITORING_ENABLED)"
	@printf "XIAN_MONITORING_PUBLIC_AUTH_CONFIRMED=%s\n" "$(XIAN_MONITORING_PUBLIC_AUTH_CONFIRMED)"
	@printf "XIAN_REQUIRE_DIGEST_PINNED_THIRD_PARTY_IMAGES=%s\n" "$(XIAN_REQUIRE_DIGEST_PINNED_THIRD_PARTY_IMAGES)"
	@printf "XIAN_COMETBFT_RPC_HOST=%s\n" "$(XIAN_COMETBFT_RPC_HOST)"
	@printf "XIAN_COMETBFT_RPC_PORT=%s\n" "$(XIAN_COMETBFT_RPC_PORT)"
	@printf "XIAN_COMETBFT_METRICS_HOST=%s\n" "$(XIAN_COMETBFT_METRICS_HOST)"
	@printf "XIAN_COMETBFT_METRICS_PORT=%s\n" "$(XIAN_COMETBFT_METRICS_PORT)"
	@printf "XIAN_APP_METRICS_ENABLED=%s\n" "$(XIAN_APP_METRICS_ENABLED)"
	@printf "XIAN_APP_METRICS_HOST=%s\n" "$(XIAN_APP_METRICS_HOST)"
	@printf "XIAN_APP_METRICS_PORT=%s\n" "$(XIAN_APP_METRICS_PORT)"
	@printf "XIAN_APP_METRICS_BDS_REFRESH_SECONDS=%s\n" "$(XIAN_APP_METRICS_BDS_REFRESH_SECONDS)"
	@printf "XIAN_PERF_ENABLED=%s\n" "$(XIAN_PERF_ENABLED)"
	@printf "XIAN_PERF_RECENT_BLOCKS=%s\n" "$(XIAN_PERF_RECENT_BLOCKS)"
	@printf "XIAN_POSTGRES_IMAGE=%s\n" "$(XIAN_POSTGRES_IMAGE)"
	@printf "XIAN_PROMETHEUS_IMAGE=%s\n" "$(XIAN_PROMETHEUS_IMAGE)"
	@printf "XIAN_PROMETHEUS_CONFIG=%s\n" "$(XIAN_PROMETHEUS_CONFIG)"
	@printf "XIAN_PROMETHEUS_HOST=%s\n" "$(XIAN_PROMETHEUS_HOST)"
	@printf "XIAN_PROMETHEUS_PORT=%s\n" "$(XIAN_PROMETHEUS_PORT)"
	@printf "XIAN_GRAFANA_IMAGE=%s\n" "$(XIAN_GRAFANA_IMAGE)"
	@printf "XIAN_NODE_EXPORTER_IMAGE=%s\n" "$(XIAN_NODE_EXPORTER_IMAGE)"
	@printf "XIAN_GRAFANA_HOST=%s\n" "$(XIAN_GRAFANA_HOST)"
	@printf "XIAN_GRAFANA_PORT=%s\n" "$(XIAN_GRAFANA_PORT)"
	@printf "XIAN_DOCKER_ABCI_MEMORY_LIMIT=%s\n" "$(XIAN_DOCKER_ABCI_MEMORY_LIMIT)"
	@printf "XIAN_DASHBOARD_HOST=%s\n" "$(XIAN_DASHBOARD_HOST)"
	@printf "XIAN_DASHBOARD_PORT=%s\n" "$(XIAN_DASHBOARD_PORT)"
	@printf "XIAN_DOCKER_ABCI_MEMORY_RESERVATION=%s\n" "$(XIAN_DOCKER_ABCI_MEMORY_RESERVATION)"
	@printf "XIAN_DOCKER_ABCI_MEMORY_SWAP=%s\n" "$(XIAN_DOCKER_ABCI_MEMORY_SWAP)"
	@printf "XIAN_DOCKER_ABCI_PIDS_LIMIT=%s\n" "$(XIAN_DOCKER_ABCI_PIDS_LIMIT)"
	@printf "XIAN_DOCKER_ABCI_NOFILE_SOFT=%s\n" "$(XIAN_DOCKER_ABCI_NOFILE_SOFT)"
	@printf "XIAN_DOCKER_ABCI_NOFILE_HARD=%s\n" "$(XIAN_DOCKER_ABCI_NOFILE_HARD)"
	@printf "XIAN_DOCKER_DASHBOARD_MEMORY_LIMIT=%s\n" "$(XIAN_DOCKER_DASHBOARD_MEMORY_LIMIT)"
	@printf "XIAN_DOCKER_DASHBOARD_MEMORY_RESERVATION=%s\n" "$(XIAN_DOCKER_DASHBOARD_MEMORY_RESERVATION)"
	@printf "XIAN_DOCKER_DASHBOARD_MEMORY_SWAP=%s\n" "$(XIAN_DOCKER_DASHBOARD_MEMORY_SWAP)"
	@printf "XIAN_DOCKER_DASHBOARD_PIDS_LIMIT=%s\n" "$(XIAN_DOCKER_DASHBOARD_PIDS_LIMIT)"
	@printf "XIAN_DOCKER_DASHBOARD_NOFILE_SOFT=%s\n" "$(XIAN_DOCKER_DASHBOARD_NOFILE_SOFT)"
	@printf "XIAN_DOCKER_DASHBOARD_NOFILE_HARD=%s\n" "$(XIAN_DOCKER_DASHBOARD_NOFILE_HARD)"
	@printf "XIAN_DOCKER_POSTGRES_MEMORY_LIMIT=%s\n" "$(XIAN_DOCKER_POSTGRES_MEMORY_LIMIT)"
	@printf "XIAN_DOCKER_POSTGRES_MEMORY_RESERVATION=%s\n" "$(XIAN_DOCKER_POSTGRES_MEMORY_RESERVATION)"
	@printf "XIAN_DOCKER_POSTGRES_MEMORY_SWAP=%s\n" "$(XIAN_DOCKER_POSTGRES_MEMORY_SWAP)"
	@printf "XIAN_DOCKER_POSTGRES_PIDS_LIMIT=%s\n" "$(XIAN_DOCKER_POSTGRES_PIDS_LIMIT)"
	@printf "XIAN_DOCKER_POSTGRES_NOFILE_SOFT=%s\n" "$(XIAN_DOCKER_POSTGRES_NOFILE_SOFT)"
	@printf "XIAN_DOCKER_POSTGRES_NOFILE_HARD=%s\n" "$(XIAN_DOCKER_POSTGRES_NOFILE_HARD)"
	@printf "XIAN_DOCKER_POSTGRAPHILE_MEMORY_LIMIT=%s\n" "$(XIAN_DOCKER_POSTGRAPHILE_MEMORY_LIMIT)"
	@printf "XIAN_DOCKER_POSTGRAPHILE_MEMORY_RESERVATION=%s\n" "$(XIAN_DOCKER_POSTGRAPHILE_MEMORY_RESERVATION)"
	@printf "XIAN_DOCKER_POSTGRAPHILE_MEMORY_SWAP=%s\n" "$(XIAN_DOCKER_POSTGRAPHILE_MEMORY_SWAP)"
	@printf "XIAN_DOCKER_POSTGRAPHILE_PIDS_LIMIT=%s\n" "$(XIAN_DOCKER_POSTGRAPHILE_PIDS_LIMIT)"
	@printf "XIAN_DOCKER_POSTGRAPHILE_NOFILE_SOFT=%s\n" "$(XIAN_DOCKER_POSTGRAPHILE_NOFILE_SOFT)"
	@printf "XIAN_DOCKER_POSTGRAPHILE_NOFILE_HARD=%s\n" "$(XIAN_DOCKER_POSTGRAPHILE_NOFILE_HARD)"
	@printf "XIAN_POSTGRAPHILE_USER=%s\n" "$(XIAN_POSTGRAPHILE_USER)"
	@printf "XIAN_POSTGRAPHILE_HOST=%s\n" "$(XIAN_POSTGRAPHILE_HOST)"
	@printf "XIAN_POSTGRAPHILE_PORT=%s\n" "$(XIAN_POSTGRAPHILE_PORT)"
	@printf "XIAN_POSTGRAPHILE_STATEMENT_TIMEOUT_MS=%s\n" "$(XIAN_POSTGRAPHILE_STATEMENT_TIMEOUT_MS)"
	@printf "XIAN_POSTGRAPHILE_BODY_SIZE_LIMIT_BYTES=%s\n" "$(XIAN_POSTGRAPHILE_BODY_SIZE_LIMIT_BYTES)"
	@printf "XIAN_POSTGRAPHILE_DISABLE_DEFAULT_MUTATIONS=%s\n" "$(XIAN_POSTGRAPHILE_DISABLE_DEFAULT_MUTATIONS)"
	@printf "XIAN_POSTGRAPHILE_SIMPLE_COLLECTIONS=%s\n" "$(XIAN_POSTGRAPHILE_SIMPLE_COLLECTIONS)"
	@printf "XIAN_POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS=%s\n" "$(XIAN_POSTGRAPHILE_SCHEMA_WAIT_TIMEOUT_SECONDS)"
	@printf "XIAN_POSTGRAPHILE_REQUIRED_TABLES=%s\n" "$(XIAN_POSTGRAPHILE_REQUIRED_TABLES)"
	@printf "XIAN_LOCALNET_NODE_MEMORY_LIMIT=%s\n" "$(XIAN_LOCALNET_NODE_MEMORY_LIMIT)"
	@printf "XIAN_LOCALNET_NODE_MEMORY_RESERVATION=%s\n" "$(XIAN_LOCALNET_NODE_MEMORY_RESERVATION)"
	@printf "XIAN_LOCALNET_NODE_MEMORY_SWAP=%s\n" "$(XIAN_LOCALNET_NODE_MEMORY_SWAP)"
	@printf "XIAN_LOCALNET_NODE_PIDS_LIMIT=%s\n" "$(XIAN_LOCALNET_NODE_PIDS_LIMIT)"
	@printf "XIAN_LOCALNET_NODE_NOFILE_SOFT=%s\n" "$(XIAN_LOCALNET_NODE_NOFILE_SOFT)"
	@printf "XIAN_LOCALNET_NODE_NOFILE_HARD=%s\n" "$(XIAN_LOCALNET_NODE_NOFILE_HARD)"
	@printf "XIAN_LOCALNET_ABCI_MEMORY_LIMIT=%s\n" "$(XIAN_LOCALNET_ABCI_MEMORY_LIMIT)"
	@printf "XIAN_LOCALNET_ABCI_MEMORY_RESERVATION=%s\n" "$(XIAN_LOCALNET_ABCI_MEMORY_RESERVATION)"
	@printf "XIAN_LOCALNET_ABCI_MEMORY_SWAP=%s\n" "$(XIAN_LOCALNET_ABCI_MEMORY_SWAP)"
	@printf "XIAN_LOCALNET_ABCI_PIDS_LIMIT=%s\n" "$(XIAN_LOCALNET_ABCI_PIDS_LIMIT)"
	@printf "XIAN_LOCALNET_ABCI_NOFILE_SOFT=%s\n" "$(XIAN_LOCALNET_ABCI_NOFILE_SOFT)"
	@printf "XIAN_LOCALNET_ABCI_NOFILE_HARD=%s\n" "$(XIAN_LOCALNET_ABCI_NOFILE_HARD)"
	@printf "XIAN_LOCALNET_COMETBFT_MEMORY_LIMIT=%s\n" "$(XIAN_LOCALNET_COMETBFT_MEMORY_LIMIT)"
	@printf "XIAN_LOCALNET_COMETBFT_MEMORY_RESERVATION=%s\n" "$(XIAN_LOCALNET_COMETBFT_MEMORY_RESERVATION)"
	@printf "XIAN_LOCALNET_COMETBFT_MEMORY_SWAP=%s\n" "$(XIAN_LOCALNET_COMETBFT_MEMORY_SWAP)"
	@printf "XIAN_LOCALNET_COMETBFT_PIDS_LIMIT=%s\n" "$(XIAN_LOCALNET_COMETBFT_PIDS_LIMIT)"
	@printf "XIAN_LOCALNET_COMETBFT_NOFILE_SOFT=%s\n" "$(XIAN_LOCALNET_COMETBFT_NOFILE_SOFT)"
	@printf "XIAN_LOCALNET_COMETBFT_NOFILE_HARD=%s\n" "$(XIAN_LOCALNET_COMETBFT_NOFILE_HARD)"

validate:
	./scripts/validate-stack.sh

release-safety:
	./scripts/release-safety.sh

cometbft-smoke:
	./scripts/smoke-stack.sh

cometbft-smoke-cli:
	./scripts/smoke-cli.sh

guard-stack-security:
	@bash -lc 'source ./scripts/stack-env.sh && export_stack_env >/dev/null'

prepare-dirs: guard-stack-security
	mkdir -p "$(XIAN_COMETBFT_HOME)" "$(XIAN_BDS_DATA_DIR)" "$(XIAN_CONTRACTS_DIR)" "$(dir $(XIAN_BDS_SNAPSHOT_PATH))"


# Dev-only contracting commands
dev-contracting-shell: dev-contracting-up

dev-contracting-up: prepare-dirs
	$(CONTRACTING_COMPOSE) up -d
	$(CONTRACTING_COMPOSE) exec contracting /bin/bash

dev-contracting-build: prepare-dirs
	$(CONTRACTING_COMPOSE) build

dev-contracting-down:
	$(CONTRACTING_COMPOSE) down


# Dev-only ABCI commands
cometbft-dev-abci-build: prepare-dirs
	$(ABCI_DEV_COMPOSE) build --no-cache

cometbft-dev-abci-up: prepare-dirs
	$(ABCI_DEV_COMPOSE) up -d

cometbft-dev-abci-down:
	$(ABCI_DEV_COMPOSE) down

cometbft-dev-abci-shell: cometbft-dev-abci-up
	$(ABCI_DEV_COMPOSE) exec abci /bin/bash


# Runtime container commands
cometbft-abci-build: prepare-dirs
	$(ABCI_COMPOSE) build --no-cache abci

cometbft-abci-up: prepare-dirs
	$(call maybe_pull_integrated,$(ABCI_COMPOSE),abci)
	$(ABCI_COMPOSE) up -d $(NODE_UP_BUILD_FLAG) abci

cometbft-abci-down:
	$(ABCI_COMPOSE) down --remove-orphans

cometbft-dashboard-build cometbft-dashboard-up cometbft-dashboard-bds-up: XIAN_DASHBOARD_ENABLED := 1

cometbft-dashboard-build: prepare-dirs
	$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml build --no-cache dashboard

cometbft-dashboard-up: prepare-dirs
	$(call maybe_pull_integrated,$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml,abci dashboard)
	$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml up -d $(DASHBOARD_UP_BUILD_FLAG) abci dashboard

cometbft-dashboard-down:
	$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml rm -sf dashboard

cometbft-dashboard-bds-up: prepare-dirs
	$(call maybe_pull_integrated,$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml -f docker-compose-abci-bds.yml,abci dashboard)
	$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml -f docker-compose-abci-bds.yml up -d $(DASHBOARD_UP_BUILD_FLAG) abci postgres postgraphile dashboard

cometbft-dashboard-bds-down:
	$(STACK_COMPOSE) --profile integrated --profile dashboard-integrated -f docker-compose-abci.yml -f docker-compose-abci-bds.yml rm -sf dashboard

cometbft-monitoring-up: prepare-dirs
	$(call maybe_pull_integrated,XIAN_PROMETHEUS_CONFIG=./monitoring/prometheus/integrated.yml $(STACK_COMPOSE) --profile integrated --profile monitoring -f docker-compose-abci.yml -f docker-compose-monitoring.yml,abci)
	XIAN_PROMETHEUS_CONFIG=./monitoring/prometheus/integrated.yml $(STACK_COMPOSE) --profile integrated --profile monitoring -f docker-compose-abci.yml -f docker-compose-monitoring.yml up -d $(NODE_UP_BUILD_FLAG) abci prometheus grafana node-exporter

cometbft-monitoring-down:
	$(STACK_COMPOSE) --profile integrated --profile monitoring -f docker-compose-abci.yml -f docker-compose-monitoring.yml rm -sf prometheus grafana node-exporter

cometbft-monitoring-bds-up: prepare-dirs
	$(call maybe_pull_integrated,XIAN_PROMETHEUS_CONFIG=./monitoring/prometheus/integrated.yml $(STACK_COMPOSE) --profile integrated --profile monitoring -f docker-compose-abci.yml -f docker-compose-abci-bds.yml -f docker-compose-monitoring.yml,abci)
	XIAN_PROMETHEUS_CONFIG=./monitoring/prometheus/integrated.yml $(STACK_COMPOSE) --profile integrated --profile monitoring -f docker-compose-abci.yml -f docker-compose-abci-bds.yml -f docker-compose-monitoring.yml up -d $(NODE_UP_BUILD_FLAG) abci postgres postgraphile prometheus grafana node-exporter

cometbft-monitoring-bds-down:
	$(STACK_COMPOSE) --profile integrated --profile monitoring -f docker-compose-abci.yml -f docker-compose-abci-bds.yml -f docker-compose-monitoring.yml rm -sf prometheus grafana node-exporter

cometbft-dev-base-abci-shell:
	$(ABCI_COMPOSE) run --rm --no-deps --entrypoint /bin/bash abci


# ABCI BDS Commands
cometbft-abci-bds-build cometbft-abci-bds-up cometbft-dashboard-bds-up cometbft-monitoring-bds-up cometbft-bds-postgres-up cometbft-bds-snapshot-export cometbft-bds-snapshot-import cometbft-node-start-bds: XIAN_BDS_ENABLED=1

cometbft-abci-bds-build: prepare-dirs
	$(ABCI_BDS_COMPOSE) build --no-cache abci postgres postgraphile

cometbft-abci-bds-up: prepare-dirs
	$(call maybe_pull_integrated,$(ABCI_BDS_COMPOSE),abci)
	$(call maybe_build_postgraphile,$(ABCI_BDS_COMPOSE))
	$(ABCI_BDS_COMPOSE) up -d $(NODE_UP_BUILD_FLAG)

cometbft-abci-bds-down:
	$(ABCI_BDS_COMPOSE) down --remove-orphans

cometbft-dev-bds-abci-shell:
	$(ABCI_BDS_COMPOSE) run --rm --no-deps --entrypoint /bin/bash abci

cometbft-wipe-bds:
	rm -rf "$(XIAN_BDS_DATA_DIR)"/*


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

.PHONY: abci-build node-init node-start node-status node-stop \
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

smoke: localnet-build
	XIAN_MALACHITE_E2E_NODE_BIN="$(MALACHITE_NODE_BIN)" \
		uv run --locked --group dev pytest -q tests/test_malachite_localnet.py::test_native_malachite_relay_and_restart

# Historical CometBFT runtime commands
cometbft-node-wipe:
	$(ABCI_COMPOSE) run --rm --no-deps --entrypoint /bin/bash abci -lc "rm -rf /root/.cometbft/xian && cometbft unsafe-reset-all"

cometbft-node-wipe-all: cometbft-wipe-bds cometbft-node-wipe

cometbft-node-reset: cometbft-node-wipe cometbft-node-init

cometbft-node-stop:
	$(ABCI_COMPOSE) down --remove-orphans

cometbft-node-start:
	$(call maybe_pull_integrated,$(ABCI_COMPOSE),abci)
	$(ABCI_COMPOSE) up -d $(NODE_UP_BUILD_FLAG) abci

cometbft-node-start-bds:
	$(call maybe_pull_integrated,$(ABCI_BDS_COMPOSE),abci)
	$(call maybe_build_postgraphile,$(ABCI_BDS_COMPOSE))
	$(ABCI_BDS_COMPOSE) up -d $(NODE_UP_BUILD_FLAG) abci postgres postgraphile

cometbft-node-init:
	$(ABCI_COMPOSE) run --rm --no-deps --entrypoint cometbft abci init

cometbft-node-configure: guard-stack-security
	@python3 ./scripts/configure_node.py

cometbft-node-id:
	$(ABCI_COMPOSE) run --rm --no-deps --entrypoint cometbft abci show-node-id

cometbft-node-status:
	@./scripts/node-status.sh

cometbft-bds-postgres-up: prepare-dirs
	$(ABCI_BDS_COMPOSE) up -d postgres
	@until $(ABCI_BDS_COMPOSE) exec -T postgres pg_isready -U xian -d xian >/dev/null 2>&1; do \
		sleep 1; \
	done

cometbft-bds-snapshot-export: cometbft-bds-postgres-up
	@case "$(abspath $(XIAN_BDS_SNAPSHOT_PATH))" in \
		"$(abspath $(XIAN_COMETBFT_HOME))"/*) ;; \
		*) echo "ERROR: XIAN_BDS_SNAPSHOT_PATH must live under XIAN_COMETBFT_HOME so the stack container can access it." >&2; exit 1 ;; \
	esac
	$(ABCI_BDS_COMPOSE) run --rm --no-deps --entrypoint /bin/bash abci -lc "xian-bds-snapshot export --output-path $(XIAN_BDS_SNAPSHOT_CONTAINER_PATH) $(if $(filter 1,$(XIAN_BDS_SNAPSHOT_FORCE)),--force,)"

cometbft-bds-snapshot-import: cometbft-bds-postgres-up
	@case "$(abspath $(XIAN_BDS_SNAPSHOT_PATH))" in \
		"$(abspath $(XIAN_COMETBFT_HOME))"/*) ;; \
		*) echo "ERROR: XIAN_BDS_SNAPSHOT_PATH must live under XIAN_COMETBFT_HOME so the stack container can access it." >&2; exit 1 ;; \
	esac
	@test -f "$(XIAN_BDS_SNAPSHOT_PATH)" || (echo "ERROR: BDS snapshot archive not found at $(XIAN_BDS_SNAPSHOT_PATH)" >&2; exit 1)
	$(ABCI_BDS_COMPOSE) run --rm --no-deps --entrypoint /bin/bash abci -lc "xian-bds-snapshot import --input-path $(XIAN_BDS_SNAPSHOT_CONTAINER_PATH) $(if $(filter 1,$(XIAN_BDS_SNAPSHOT_CLEAR_SPOOL)),--clear-spool,)"

cometbft-storage-report:
	@python3 ./scripts/storage-report.py


# ── Localnet (multi-node) ────────────────────────────────────────────

cometbft-localnet-init:
	uv run --locked --project "$(XIAN_ABCI_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-init.py --nodes $(LOCALNET_NODES) --validator-key-type "$(LOCALNET_VALIDATOR_KEY_TYPE)" --genesis-network "$(XIAN_LOCALNET_GENESIS_NETWORK)" --clean

cometbft-localnet-build:
	$(LOCALNET_COMPOSE) build $(LOCALNET_BUILD_SERVICE)

cometbft-localnet-up:
	@if [ ! -f docker-compose-localnet.yml ]; then \
		echo "ERROR: Run 'make cometbft-localnet-init' first." >&2; exit 1; \
	fi
	$(LOCALNET_COMPOSE) up -d

cometbft-localnet-down:
	@if [ -f docker-compose-localnet.yml ]; then \
		$(LOCALNET_COMPOSE) down $(if $(filter 1,$(LOCALNET_REMOVE_VOLUMES)),--volumes); \
	fi

cometbft-localnet-status:
	@./scripts/localnet-status.sh

cometbft-localnet-dex-bootstrap:
	uv run --project "$(XIAN_PY_DIR)" --extra hybrid --with "$(XIAN_CONTRACTING_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-dex-bootstrap.py \
		--dex-bundle "$(XIAN_DEX_BUNDLE)" \
		$(if $(XIAN_DEX_CONTRACTS_DIR),--dex-contracts-dir "$(XIAN_DEX_CONTRACTS_DIR)",) \
		$(if $(XIAN_DEX_BOOTSTRAP_RPC_URL),--rpc-url "$(XIAN_DEX_BOOTSTRAP_RPC_URL)",) \
		$(if $(XIAN_DEX_BOOTSTRAP_CHAIN_ID),--chain-id "$(XIAN_DEX_BOOTSTRAP_CHAIN_ID)",) \
		--validator-key-path "$(XIAN_DEX_VALIDATOR_KEY_PATH)" \
		$(if $(filter 1,$(LOCALNET_DEX_DEPLOY_HELPER)),--deploy-helper,--no-deploy-helper) \
		$(if $(filter 1,$(LOCALNET_DEX_SEED_DEMO_POOL)),--seed-demo-pool,--no-seed-demo-pool) \
		$(if $(filter 1,$(LOCALNET_DEX_TOP_UP_LIQUIDITY)),--top-up-liquidity,--no-top-up-liquidity) \
		$(if $(filter 1,$(LOCALNET_DEX_EMIT_TEST_SWAP)),--emit-test-swap,--no-emit-test-swap) \
		--demo-token-contract "$(LOCALNET_DEX_DEMO_TOKEN_CONTRACT)" \
		--demo-lp-contract "$(LOCALNET_DEX_DEMO_LP_CONTRACT)" \
		--demo-token-name "$(LOCALNET_DEX_DEMO_TOKEN_NAME)" \
		--demo-token-symbol "$(LOCALNET_DEX_DEMO_TOKEN_SYMBOL)" \
		--demo-token-supply $(LOCALNET_DEX_DEMO_TOKEN_SUPPLY) \
		--demo-token-precision $(LOCALNET_DEX_DEMO_TOKEN_PRECISION) \
		--liquidity-currency-amount $(LOCALNET_DEX_LIQUIDITY_CURRENCY_AMOUNT) \
		--liquidity-demo-token-amount $(LOCALNET_DEX_LIQUIDITY_DEMO_TOKEN_AMOUNT) \
		--test-swap-amount $(LOCALNET_DEX_TEST_SWAP_AMOUNT)

cometbft-localnet-workload:
	uv run --project "$(XIAN_PY_DIR)" --with "$(XIAN_CONTRACTING_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-workload.py \
		--scenario "$(LOCALNET_WORKLOAD_SCENARIO)" \
		--seed "$(LOCALNET_WORKLOAD_SEED)" \
		--counter-ops $(LOCALNET_COUNTER_OPS) \
		--dex-rounds $(LOCALNET_DEX_ROUNDS) \
		--throughput-ops $(LOCALNET_THROUGHPUT_OPS) \
		--wallet-count $(LOCALNET_WORKLOAD_WALLET_COUNT) \
		--submit-workers $(LOCALNET_SUBMIT_WORKERS) \
		--broadcast-mode "$(LOCALNET_BROADCAST_MODE)" \
		--receipt-timeout-seconds $(LOCALNET_RECEIPT_TIMEOUT_SECONDS) \
		--heavy-rounds $(LOCALNET_HEAVY_ROUNDS) \
		--state-sample-nodes $(LOCALNET_STATE_SAMPLE_NODES) \
		--app-hash-window $(LOCALNET_APP_HASH_WINDOW) \
		--receipt-resolution "$(LOCALNET_RECEIPT_RESOLUTION)" \
		--receipt-workers $(LOCALNET_RECEIPT_WORKERS) \
		$(if $(filter 0,$(LOCALNET_WORKLOAD_MEASURE_MEMORY)),--no-measure-memory,--measure-memory)

cometbft-localnet-memwatch:
	uv run --project "$(XIAN_PY_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-memwatch.py $(LOCALNET_MEMWATCH_MINUTES)

cometbft-localnet-leak-hunt:
	uv run --project "$(XIAN_PY_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-leak-hunt.py $(LOCALNET_LEAK_HUNT_MINUTES)

ifneq ($(filter core full,$(LOCALNET_E2E_SUITE)),)
localnet-e2e: matrict-localnet-inputs
endif

.PHONY: matrict-localnet-inputs
matrict-localnet-inputs:
	XIAN_JS_DIR="$(XIAN_JS_DIR)" ./scripts/prepare-matrict-localnet.sh $(if $(filter malachite,$(LOCALNET_E2E_ENGINE)),--native)

localnet-e2e:
	uv run --frozen --project "$(CURDIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-e2e.py \
		--engine "$(LOCALNET_E2E_ENGINE)" \
		$(if $(strip $(LOCALNET_E2E_NODE_BIN)),--malachite-node-bin "$(LOCALNET_E2E_NODE_BIN)") \
		--xian-js-dir "$(XIAN_JS_DIR)" \
		--suite "$(LOCALNET_E2E_SUITE)" \
		$(if $(filter 0,$(LOCALNET_E2E_BOOTSTRAP)),--no-bootstrap,--bootstrap) \
		$(if $(filter 1,$(LOCALNET_E2E_BUILD)),--build,--no-build) \
		--nodes $(LOCALNET_E2E_NODES) \
		--genesis-network "$(LOCALNET_E2E_GENESIS_NETWORK)" \
		--bds-node-index $(LOCALNET_E2E_BDS_NODE_INDEX) \
		--port-offset $(LOCALNET_E2E_PORT_OFFSET) \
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

cometbft-localnet-node-report:
	python3 ./scripts/localnet_node_report.py \
		--timeout-seconds 5

cometbft-localnet-vm-tps-bench:
	@bash -lc 'set -euo pipefail; \
		trap "cd \"$(CURDIR)\" && $(MAKE) cometbft-localnet-down >/dev/null" EXIT; \
		cd "$(CURDIR)"; \
		XIAN_LOCALNET_PROFILE="$(LOCALNET_TPS_BENCH_PROFILE)" \
		XIAN_LOCALNET_PORT_OFFSET="$(LOCALNET_TPS_BENCH_PORT_OFFSET)" \
		LOCALNET_NODES="$(LOCALNET_TPS_BENCH_NODES)" \
		$(MAKE) cometbft-localnet-init cometbft-localnet-build cometbft-localnet-up; \
		uv run --project "$(XIAN_PY_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-tps-bench.py \
			--scenario "$(LOCALNET_TPS_BENCH_SCENARIO)" \
			--ops $(LOCALNET_TPS_BENCH_OPS) \
			--wallet-count $(LOCALNET_TPS_BENCH_WALLET_COUNT) \
			--submit-workers $(LOCALNET_TPS_BENCH_SUBMIT_WORKERS) \
			--receipt-workers $(LOCALNET_TPS_BENCH_RECEIPT_WORKERS) \
			--receipt-timeout-seconds $(LOCALNET_TPS_BENCH_RECEIPT_TIMEOUT_SECONDS) \
			--heavy-rounds $(LOCALNET_TPS_BENCH_HEAVY_ROUNDS) $(LOCALNET_TPS_BENCH_ARGS); \
	'

cometbft-localnet-protocol-safety:
	uv run --project "$(XIAN_ABCI_DIR)" --with "$(XIAN_PY_DIR)" --python "$(XIAN_STACK_PYTHON)" python3 ./scripts/localnet-protocol-safety.py \
		$(if $(filter 0,$(LOCALNET_PROTOCOL_SAFETY_BOOTSTRAP)),--no-bootstrap,--bootstrap) \
		$(if $(filter 1,$(LOCALNET_PROTOCOL_SAFETY_BUILD)),--build,--no-build) \
		--nodes $(LOCALNET_PROTOCOL_SAFETY_NODES) \
		--genesis-network "$(LOCALNET_PROTOCOL_SAFETY_GENESIS_NETWORK)" \
		--port-offset $(LOCALNET_PROTOCOL_SAFETY_PORT_OFFSET) \
		--seed "$(LOCALNET_PROTOCOL_SAFETY_SEED)" \
		--log-level "$(LOCALNET_PROTOCOL_SAFETY_LOG_LEVEL)" \
		--rpc-timeout-seconds $(LOCALNET_PROTOCOL_SAFETY_RPC_TIMEOUT_SECONDS)

cometbft-localnet-logs:
	$(LOCALNET_COMPOSE) logs -f --tail=50

cometbft-localnet-shell:
	$(LOCALNET_COMPOSE) exec node-0 /bin/bash

cometbft-localnet-clean:
	@if [ "$(FORCE)" != "1" ]; then \
		echo "localnet-clean will delete .localnet/, its Docker volumes, and docker-compose-localnet.yml."; \
		echo "All localnet state (keys, data, logs) will be lost."; \
		echo "Re-run with FORCE=1 to confirm: make cometbft-localnet-clean FORCE=1"; \
		exit 1; \
	fi
	$(MAKE) cometbft-localnet-down LOCALNET_REMOVE_VOLUMES=1
	rm -rf .localnet
	rm -f docker-compose-localnet.yml
