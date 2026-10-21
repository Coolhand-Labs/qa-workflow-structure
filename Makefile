.PHONY: demo down reset restart-jira bootstrap logs smoke-jira

COMPOSE := docker compose

## demo: start everything and configure Jira (safe to run again)
demo: .env
	@grep -q '^ANTHROPIC_API_KEY=.\+' .env || { echo "Set ANTHROPIC_API_KEY in .env first."; exit 1; }
	$(COMPOSE) up -d jira-db jira
	$(COMPOSE) run --rm bootstrap

## bootstrap: re-run Jira configuration only
bootstrap:
	$(COMPOSE) run --rm bootstrap

## restart-jira: restart Jira, which also renews the 3-hour license
restart-jira:
	$(COMPOSE) restart jira
	$(COMPOSE) run --rm bootstrap

## down: stop everything, keep the data
down:
	$(COMPOSE) down

## reset: stop everything and delete all data, back to a fresh first start
reset:
	$(COMPOSE) down -v
	rm -rf .state

logs:
	$(COMPOSE) logs -f jira

## smoke-jira: check the Jira configuration end to end (needs python3 on the host)
smoke-jira:
	python3 tests/smoke/jira_smoke.py

.env:
	@echo "No .env yet: copying .env.example. Fill in ANTHROPIC_API_KEY, then run make demo again."
	@cp .env.example .env
	@exit 1
