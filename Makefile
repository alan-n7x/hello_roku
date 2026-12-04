PY ?= python3
ROKU ?= $(PY) tools/roku.py
IP ?= $(ROKU_IP)
ARGS ?=

.DEFAULT_GOAL := help
.PHONY: help validate package verify check bump devices deploy watch launch logs clean

help: ## lista os comandos
	@$(ROKU) --help

validate: ## valida manifest, entrypoint e referencias pkg:/
	@$(ROKU) validate $(ARGS)

package: ## gera dist/<slug>-<versao>.zip
	@$(ROKU) package $(ARGS)

verify: ## testa o zip (estrutura, refs pkg:/, sha256)
	@$(ROKU) verify $(ARGS)

check: validate package verify ## pipeline completo local

bump: ## sobe versao + commit + tag + push (make bump PART=build|minor|major)
	@test -n "$(PART)" || { echo "uso: make bump PART=build|minor|major   (ARGS=\"--dry-run\" para simular)"; exit 1; }
	@$(ROKU) bump $(PART) $(ARGS)

devices: ## descobre Rokus na rede
	@$(ROKU) devices

deploy: ## build + sideload + launch  (make deploy IP=192.168.2.103 ARGS="--logs 20")
	@$(ROKU) deploy $(if $(IP),--ip $(IP)) $(ARGS)

watch: ## redeploy automatico ao salvar (Ctrl+C para parar)
	@$(ROKU) watch $(if $(IP),--ip $(IP)) $(ARGS)

launch: ## abre o canal de dev na TV
	@$(ROKU) launch $(if $(IP),--ip $(IP))

logs: ## console de debug em tempo real
	@$(ROKU) logs $(if $(IP),--ip $(IP)) $(ARGS)

clean: ## remove os artefatos de build
	rm -rf dist
