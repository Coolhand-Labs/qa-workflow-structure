.PHONY: demo runtime open agent-logs down reset restart-jira bootstrap story logs smoke-jira smoke-stack smoke-happy smoke-revise smoke-redundancy drills metrics test test-python test-java parity-cases

COMPOSE := docker compose
# The listener and agent implementation: python (app/) or java (app-java/). Set
# APP_RUNTIME in .env, or switch a running demo with make runtime RUNTIME=java.
APP_RUNTIME := $(or $(shell grep -s '^APP_RUNTIME=' .env | cut -d= -f2-),python)

## demo: start everything and configure Jira (safe to run again)
demo: .env
	@grep -q '^ANTHROPIC_API_KEY=.\+' .env || grep -q '^LLM_MODE=stub' .env || \
		{ echo "Set ANTHROPIC_API_KEY in .env first (or LLM_MODE=stub to run without the Claude API)."; exit 1; }
	@case "$(APP_RUNTIME)" in python|java) ;; *) echo "APP_RUNTIME must be python or java, not '$(APP_RUNTIME)'."; exit 1;; esac
	@mkdir -p .state
	# The listener starts first: Jira doesn't retry webhooks it can't deliver.
	$(COMPOSE) up -d --build --wait coord-db listener-app listener mail
	$(COMPOSE) up -d jira-db jira
	$(COMPOSE) run --rm bootstrap
	@echo ""
	@echo "Listener health: http://localhost:$${LISTENER_PORT:-8090}/health   Mail: http://localhost:$${MAIL_UI_PORT:-8025}   Runtime: $(APP_RUNTIME)"

## runtime: show the listener runtime, or switch it: make runtime RUNTIME=java (or python). Jira, tickets and plans stay.
runtime:
	@if [ -z "$(RUNTIME)" ]; then echo "Runtime: $(APP_RUNTIME) (switch with make runtime RUNTIME=python|java)"; exit 0; fi; \
	case "$(RUNTIME)" in python|java) ;; *) echo "RUNTIME must be python or java"; exit 1;; esac; \
	if grep -q '^APP_RUNTIME=' .env; then sed -i.bak 's/^APP_RUNTIME=.*/APP_RUNTIME=$(RUNTIME)/' .env && rm -f .env.bak; \
	else printf '\nAPP_RUNTIME=$(RUNTIME)\n' >> .env; fi; \
	echo "Switching the listener copies to $(RUNTIME)..."; \
	$(COMPOSE) up -d --build --wait listener-app && echo "Runtime: $(RUNTIME)"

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

## open: open the demo's Jira board in your browser and print the logins
open:
	@port=$$(grep -s '^JIRA_PORT=' .env | cut -d= -f2-); url="http://localhost:$${port:-8080}/projects/QA"; \
	reviewer=$$(grep -s '^JIRA_REVIEWER_PASSWORD=' .env | cut -d= -f2-); admin=$$(grep -s '^JIRA_ADMIN_PASSWORD=' .env | cut -d= -f2-); \
	mail=$$(grep -s '^MAIL_UI_PORT=' .env | cut -d= -f2-); \
	echo "Jira board:  $$url"; \
	echo "Log in as:   reviewer / $${reviewer:-reviewer-demo}   (uses Start Test Planning, Pass Review, Fail Review)"; \
	echo "             admin / $${admin:-admin-demo}   (Jira administrator)"; \
	echo "Ops email:   http://localhost:$${mail:-8025}"; \
	if command -v open >/dev/null; then open "$$url"; elif command -v xdg-open >/dev/null; then xdg-open "$$url"; fi

## down: stop everything, keep the data
down:
	$(COMPOSE) down

## reset: stop everything and delete all data, back to a fresh first start
reset:
	$(COMPOSE) down -v
	rm -rf .state

## logs: follow Jira's own logs
logs:
	$(COMPOSE) logs -f jira

## agent-logs: follow what the listener copies and agent runs are doing (claims, model calls, posted plans)
agent-logs:
	$(COMPOSE) logs -f listener-app | grep --line-buffered -v '/health'

## test: both runtimes' unit tests, the parity cases, and claim tests against the coordination database (no Jira needed)
test: test-python test-java

## test-python: the Python runtime's tests (app/)
test-python:
	APP_RUNTIME=python $(COMPOSE) build listener-app
	$(COMPOSE) up -d --wait coord-db
	APP_RUNTIME=python $(COMPOSE) run --rm --no-deps -T -e LLM_MODE=stub -v ./tests:/srv/tests -v ./generator:/srv/generator:ro \
		-v ./stories:/srv/stories:ro -v ./jira:/srv/jira:ro --entrypoint sh listener-app \
		-c "pip install -q --root-user-action=ignore -r app/requirements-dev.txt && python -m pytest -q -p no:cacheprovider tests/unit tests/integration"

## test-java: coolhand-java's tests, then the Java runtime's (app-java/), including the parity cases
test-java:
	$(COMPOSE) up -d --wait coord-db
	$(COMPOSE) run --rm -T java-build sh -c \
		"mvn -B -q -f coolhand-java/pom.xml install && mvn -B -q -f app-java/pom.xml verify && echo 'coolhand-java and app-java: all tests passed'"

## parity-cases: rebuild tests/parity/cases.json from the Python runtime after an intended behaviour change
parity-cases:
	APP_RUNTIME=python $(COMPOSE) build listener-app
	APP_RUNTIME=python $(COMPOSE) run --rm --no-deps -T -e LLM_MODE=stub -v ./tests:/srv/tests -v ./generator:/srv/generator:ro \
		-v ./stories:/srv/stories:ro -v ./jira:/srv/jira:ro --entrypoint python listener-app tests/parity/build_cases.py

## smoke-stack: check the running stack: listener copies, schema, signed webhooks through the load balancer
smoke-stack:
	python3 tests/smoke/stack_smoke.py

## smoke-happy: story -> plan v1 -> In Review -> Pass Review, end to end (STORY_FILE=... to pick a story)
smoke-happy:
	python3 tests/smoke/happy_path.py

## smoke-revise: Fail Review with comments -> v2, Fail Review with none -> asks, then Pass Review
smoke-revise:
	python3 tests/smoke/revision_path.py

## smoke-redundancy: 11 copies of one webhook across both listener copies -> one run; one copy stopped -> nothing lost
smoke-redundancy:
	python3 tests/smoke/redundancy.py

## drills: run every failure drill in order (stub model, short timings; about 10 minutes)
drills:
	python3 drills/run.py all

## drill-<name>: one failure drill, e.g. make drill-kill-run (list: python3 drills/run.py)
drill-%:
	python3 drills/run.py $*

## metrics: check the success criteria against what has happened so far (Jira history and the coordination database)
metrics:
	python3 scripts/metrics.py

## smoke-jira: check the Jira configuration end to end (needs python3 on the host)
smoke-jira:
	python3 tests/smoke/jira_smoke.py

.env:
	@echo "No .env yet: copying .env.example. Fill in ANTHROPIC_API_KEY, then run make demo again."
	@cp .env.example .env
	@exit 1
