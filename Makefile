.PHONY: demo down reset restart-jira bootstrap story logs smoke-jira smoke-stack smoke-happy smoke-revise test

COMPOSE := docker compose

## demo: start everything and configure Jira (safe to run again)
demo: .env
	@grep -q '^ANTHROPIC_API_KEY=.\+' .env || { echo "Set ANTHROPIC_API_KEY in .env first."; exit 1; }
	@mkdir -p .state
	# The listener starts first: Jira doesn't retry webhooks it can't deliver.
	$(COMPOSE) up -d --build --wait coord-db listener-app listener mail
	$(COMPOSE) up -d jira-db jira
	$(COMPOSE) run --rm bootstrap
	@echo ""
	@echo "Listener health: http://localhost:$${LISTENER_PORT:-8090}/health   Mail: http://localhost:$${MAIL_UI_PORT:-8025}"

## bootstrap: re-run Jira configuration only
bootstrap:
	$(COMPOSE) run --rm bootstrap

## story: create a story in Backlog from a file, e.g. make story FILE=stories/01-cancel-visit.md
story:
	@test -n "$(FILE)" || { echo "Usage: make story FILE=stories/<name>.md"; exit 1; }
	$(COMPOSE) run --rm -T bootstrap python -u /repo/jira/bootstrap/create_story.py /repo/$(FILE)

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

## test: unit tests, plus claim tests against the coordination database (no Jira needed)
test:
	$(COMPOSE) build listener-app
	$(COMPOSE) up -d --wait coord-db
	$(COMPOSE) run --rm --no-deps -T -e LLM_MODE=stub -v ./tests:/srv/tests -v ./generator:/srv/generator:ro \
		-v ./stories:/srv/stories:ro -v ./jira:/srv/jira:ro --entrypoint sh listener-app \
		-c "pip install -q --root-user-action=ignore -r app/requirements-dev.txt && python -m pytest -q -p no:cacheprovider tests/unit tests/integration"

## smoke-stack: check the running stack: listener copies, schema, signed webhooks through the load balancer
smoke-stack:
	python3 tests/smoke/stack_smoke.py

## smoke-happy: story -> plan v1 -> In Review -> Pass Review, end to end (STORY_FILE=... to pick a story)
smoke-happy:
	python3 tests/smoke/happy_path.py

## smoke-revise: Fail Review with comments -> v2, Fail Review with none -> asks, then Pass Review
smoke-revise:
	python3 tests/smoke/revision_path.py

## smoke-jira: check the Jira configuration end to end (needs python3 on the host)
smoke-jira:
	python3 tests/smoke/jira_smoke.py

.env:
	@echo "No .env yet: copying .env.example. Fill in ANTHROPIC_API_KEY, then run make demo again."
	@cp .env.example .env
	@exit 1
