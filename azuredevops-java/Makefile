.PHONY: demo bootstrap open down reset story logs agent-logs tunnel-url test smoke-ado smoke-stack smoke-happy smoke-revise smoke-redundancy drills metrics

COMPOSE := docker compose

## demo: start everything; create the Azure DevOps project on first run, or resume it (safe to run again)
demo: .env
	@grep -q '^ADO_ORG_URL=https://.\+' .env && grep -q '^ADO_PAT=.\+' .env || \
		{ echo "Set ADO_ORG_URL (e.g. https://dev.azure.com/your-org) and ADO_PAT in .env first (see README.md)."; exit 1; }
	@grep -q '^ANTHROPIC_API_KEY=.\+' .env || grep -q '^LLM_MODE=stub' .env || \
		{ echo "Set ANTHROPIC_API_KEY in .env first (or LLM_MODE=stub to run without the Claude API)."; exit 1; }
	@mkdir -p .state
	# The listener and tunnel start first: Azure DevOps sends service hooks as soon as they exist.
	$(COMPOSE) up -d --build --wait coord-db listener-app listener mail
	$(COMPOSE) up -d tunnel
	$(COMPOSE) run --rm tools
	@echo ""
	@echo "Listener health: http://localhost:$${LISTENER_PORT:-8190}/health   Mail: http://localhost:$${MAIL_UI_PORT:-8125}"

## bootstrap: re-run the Azure DevOps setup only (also re-points the service hooks at the current tunnel)
bootstrap:
	$(COMPOSE) run --rm tools

## open: open the demo's Azure DevOps board in your browser
open:
	@url=$$(python3 -c "import json; print(json.load(open('.state/ado.json'))['board_url'])" 2>/dev/null) || \
		{ echo "No Azure DevOps project yet: run make demo first."; exit 1; }; \
	mail=$$(grep -s '^MAIL_UI_PORT=' .env | cut -d= -f2-); \
	echo "Board:      $$url"; \
	echo "Log in as:  the owner of ADO_PAT (moves stories through the workflow by changing State)"; \
	echo "Ops email:  http://localhost:$${mail:-8125}"; \
	if command -v open >/dev/null; then open "$$url"; elif command -v xdg-open >/dev/null; then xdg-open "$$url"; fi

## down: stop everything and pause the service hooks; the Azure DevOps project and all data are kept
down:
	-$(COMPOSE) run --rm --no-deps tools python -u /repo/ado/pause.py
	$(COMPOSE) --profile tools down

## reset: delete the Azure DevOps project and its process, and all local data (back to a fresh first start)
reset:
	$(COMPOSE) run --rm --no-deps tools python -u /repo/ado/destroy.py
	$(COMPOSE) --profile tools down -v
	rm -rf .state

## story: create a story in New from a file in ../stories, e.g. make story FILE=stories/01-cancel-visit.md
story:
	@test -n "$(FILE)" || { echo "Usage: make story FILE=stories/<name>.md"; exit 1; }
	$(COMPOSE) run --rm --no-deps -T tools python -u /repo/ado/create_story.py /repo/$(FILE)

## logs: follow the tunnel's and load balancer's logs
logs:
	$(COMPOSE) logs -f tunnel listener

## agent-logs: follow what the listener copies and agent runs are doing (claims, model calls, posted plans)
agent-logs:
	$(COMPOSE) logs -f listener-app | grep --line-buffered -v '/health'

## tunnel-url: print the tunnel's current public address
tunnel-url:
	@$(COMPOSE) run --rm --no-deps -T tools python -u /repo/ado/tunnel.py

## test: Java unit tests, the parity cases, and claim tests against the coordination database (no Azure DevOps needed)
test:
	$(COMPOSE) build java-build
	$(COMPOSE) up -d --wait coord-db
	$(COMPOSE) run --rm -T java-build mvn -B -q verify -Dqademo.root=/srv
	@echo "Java tests passed."

## smoke-ado: check the Azure DevOps setup: process, states, fields, rule, project, service hooks
smoke-ado:
	python3 tests/smoke/ado_smoke.py

## smoke-stack: check the running stack: listener copies, schema, webhooks through the load balancer and the tunnel
smoke-stack:
	python3 tests/smoke/stack_smoke.py

## smoke-happy: story -> plan v1 -> In Review -> Pass Review, end to end (STORY_FILE=... to pick a story)
smoke-happy:
	python3 tests/smoke/happy_path.py

## smoke-revise: Fail Review with comments -> v2, Fail Review with none -> asks, then Pass Review
smoke-revise:
	python3 tests/smoke/revision_path.py

## smoke-redundancy: 10 copies of one webhook across both listener copies -> one run
smoke-redundancy:
	python3 tests/smoke/redundancy.py

## drills: run every failure drill in order (stub model, short timings)
drills:
	python3 drills/run.py all

## drill-<name>: one failure drill, e.g. make drill-kill-run (list: python3 drills/run.py)
drill-%:
	python3 drills/run.py $*

## metrics: check the success criteria against what has happened so far (Azure DevOps history and the coordination database)
metrics:
	python3 scripts/metrics.py

.env:
	@echo "No .env yet: copying .env.example. Fill in ADO_ORG_URL, ADO_PAT and ANTHROPIC_API_KEY, then run make demo again."
	@cp .env.example .env
	@exit 1
