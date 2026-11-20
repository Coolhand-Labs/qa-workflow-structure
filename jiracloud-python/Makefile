.PHONY: help login demo plan deploy bootstrap open mail down reset story logs agent-logs test tools \
	smoke-jira smoke-stack smoke-happy smoke-revise smoke-redundancy drills metrics

COMPOSE := docker compose
# The tools container: Azure CLI, Terraform, kubectl/kubelogin, Python. See tools/Dockerfile.
TOOLS := $(COMPOSE) run --rm tools ./scripts/cloud.sh

help:
	@grep -E '^## ' Makefile | sed 's/^## /  make /'

## login: sign in to Azure in your browser (needs the Azure CLI here: brew install azure-cli)
login: .env
	@command -v az >/dev/null || { echo "Install the Azure CLI first: brew install azure-cli"; exit 1; }
	az login --only-show-errors -o none
	@sub=$$(grep -s '^AZURE_SUBSCRIPTION_ID=' .env | cut -d= -f2-); \
	if [ -n "$$sub" ]; then az account set --subscription "$$sub"; fi; \
	az account show --query "{subscription: name, id: id, tenant: tenantId}" -o table; \
	[ -n "$$sub" ] || echo "Set AZURE_SUBSCRIPTION_ID in .env to the subscription id above (or another of yours)."

## demo: create or resume everything: Azure (Terraform), the agent in AKS, Jira Cloud (safe to run again)
demo: .env tools
	@grep -q '^AZURE_SUBSCRIPTION_ID=.\+' .env || { echo "Set AZURE_SUBSCRIPTION_ID in .env (make login lists yours)."; exit 1; }
	@for v in JIRA_SITE JIRA_ADMIN_EMAIL JIRA_ADMIN_TOKEN JIRA_AGENT_EMAIL JIRA_AGENT_TOKEN; do \
		grep -q "^$$v=.\+" .env || { echo "Set $$v in .env first (see .env.example)."; exit 1; }; done
	@mkdir -p .state
	$(TOOLS) up

## plan: show what make demo's Terraform step would create or change in Azure, without changing anything
plan: .env tools
	@grep -q '^AZURE_SUBSCRIPTION_ID=.\+' .env || { echo "Set AZURE_SUBSCRIPTION_ID in .env (make login lists yours)."; exit 1; }
	@mkdir -p .state
	$(TOOLS) plan

## deploy: rebuild the agent's image (picks up changes to app/, shared/ and generator/) and roll it out
deploy: tools
	$(TOOLS) deploy

## bootstrap: re-run the Jira Cloud setup only (and re-point the webhook)
bootstrap: tools
	$(TOOLS) bootstrap

## open: open the demo's Jira board in your browser
open:
	@url=$$(python3 -c 'import json; print(json.load(open(".state/jira.json"))["board_url"])' 2>/dev/null) || { echo "Run make demo first."; exit 1; }; \
	echo "Jira board: $$url"; echo "You are the reviewer (Pass Review, Fail Review). The agent is the service account."; \
	if command -v open >/dev/null; then open "$$url"; elif command -v xdg-open >/dev/null; then xdg-open "$$url"; fi

## mail: show the ops and TechOps emails at http://localhost:8325 (forwards to mailpit in AKS)
mail: tools
	$(COMPOSE) run --rm -p $${MAIL_UI_PORT:-8325}:$${MAIL_UI_PORT:-8325} tools ./scripts/cloud.sh mail

## down: pause: turn the Jira webhook off and stop the cluster and database (everything is kept)
down: tools
	$(TOOLS) down

## reset: delete what the demo created in Jira Cloud and Azure, then local state
reset: tools
	$(TOOLS) reset
	rm -rf .state

## story: create a story in Backlog from a file in ../stories, e.g. make story FILE=stories/01-cancel-visit.md
story: tools
	@test -n "$(FILE)" || { echo "Usage: make story FILE=stories/<name>.md"; exit 1; }
	$(TOOLS) story $(FILE)

## logs: follow every listener copy's logs in AKS
logs: tools
	$(TOOLS) kubectl logs -f -l app=listener-app --prefix --max-log-requests=4

## agent-logs: follow what the listener copies and agent runs are doing (claims, model calls, posted plans)
agent-logs: tools
	$(TOOLS) kubectl logs -f -l app=listener-app --prefix --max-log-requests=4 | grep --line-buffered -v '/health'

## test: unit tests, plus claim tests against a local database (no Azure or Jira needed)
test:
	@./scripts/build-context.sh >/dev/null
	$(COMPOSE) --profile test build agent
	$(COMPOSE) --profile test up -d --wait coord-db
	@# The local database is only for these tests (the demo's own runs in AKS), so it goes afterwards, pass or fail.
	$(COMPOSE) --profile test run --rm --no-deps -T --user root -v ./tests:/srv/tests -v ../stories:/srv/stories:ro -v ./jira:/srv/jira:ro \
		--entrypoint sh agent -c "pip install -q --root-user-action=ignore -r app/requirements-dev.txt && python -m pytest -q -p no:cacheprovider tests/unit tests/integration"; \
	status=$$?; $(COMPOSE) --profile test rm -fsv coord-db >/dev/null 2>&1; exit $$status

## smoke-jira: check the Jira Cloud setup: logins, project, workflow, roles, webhook
smoke-jira: tools
	$(TOOLS) run tests/smoke/jira_smoke.py

## smoke-stack: check the running stack: both listener copies, the schema, signed webhooks through the ingress
smoke-stack: tools
	$(TOOLS) run tests/smoke/stack_smoke.py

## smoke-happy: story -> plan v1 -> In Review -> Pass Review, end to end (STORY_FILE=... to pick a story)
smoke-happy: tools
	$(COMPOSE) run --rm -e STORY_FILE tools ./scripts/cloud.sh run tests/smoke/happy_path.py

## smoke-revise: Fail Review with comments -> v2, Fail Review with none -> asks, then Pass Review
smoke-revise: tools
	$(TOOLS) run tests/smoke/revision_path.py

## smoke-redundancy: 11 copies of one webhook across both listener copies start one run
smoke-redundancy: tools
	$(TOOLS) run tests/smoke/redundancy.py

## drills: every failure drill, with the stub model (free); drill-<name> runs one
drills: tools
	$(TOOLS) run drills/run.py all

drill-%: tools
	$(TOOLS) run drills/run.py $*

## metrics: the plan's success criteria, from Jira's history and the coordination database
metrics: tools
	$(TOOLS) run scripts/metrics.py

tools:
	@$(COMPOSE) build -q tools

.env:
	cp .env.example .env
	@echo "Created .env from .env.example. Fill it in (see README.md), then run make login and make demo."
	@exit 1
