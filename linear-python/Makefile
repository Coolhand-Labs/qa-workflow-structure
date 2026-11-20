.PHONY: help demo bootstrap story open mail tunnel-url down reset logs agent-logs test \
	smoke-linear smoke-stack smoke-happy smoke-revise smoke-redundancy drills metrics

COMPOSE := docker compose
TOOLS := $(COMPOSE) run --rm --no-deps -T tools python -u

help:
	@grep -E '^## ' Makefile | sed 's/^## /  make /'

## demo: start everything and set up the demo's team in your Linear workspace (safe to run again)
demo: .env
	@for v in LINEAR_ADMIN_API_KEY LINEAR_AGENT_CLIENT_ID LINEAR_AGENT_CLIENT_SECRET; do \
		grep -q "^$$v=.\+" .env || { echo "Set $$v in .env first (see README.md, \"Your Linear workspace\")."; exit 1; }; done
	@grep -q '^ANTHROPIC_API_KEY=.\+' .env || grep -q '^LLM_MODE=stub' .env || \
		{ echo "Set ANTHROPIC_API_KEY in .env first (or LLM_MODE=stub to run without the Claude API)."; exit 1; }
	@mkdir -p .state
	# The listener and tunnel start first: Linear sends webhooks as soon as the webhook exists.
	$(COMPOSE) up -d --build --wait coord-db listener-app listener mail
	$(COMPOSE) up -d tunnel
	$(COMPOSE) run --rm tools python -u /repo/linear/bootstrap.py
	@echo ""
	@echo "Listener health: http://localhost:$${LISTENER_PORT:-8490}/health   Mail: http://localhost:$${MAIL_UI_PORT:-8425}"

## bootstrap: re-run the Linear setup only (and point the webhook at the current tunnel)
bootstrap:
	$(COMPOSE) run --rm tools python -u /repo/linear/bootstrap.py

## story: create a story in Backlog from a file in ../stories, e.g. make story FILE=stories/01-cancel-visit.md
story:
	@test -n "$(FILE)" || { echo "Usage: make story FILE=stories/<name>.md"; exit 1; }
	$(TOOLS) /repo/linear/create_story.py /repo/$(FILE)

## open: open the demo's team in Linear
open:
	@url=$$(python3 -c 'import json; print(json.load(open(".state/linear.json"))["team_url"])' 2>/dev/null) || { echo "Run make demo first."; exit 1; }; \
	echo "Linear team: $$url"; echo "You are the reviewer (Start Test Planning, Pass Review, Fail Review). The agent is the app."; \
	echo "Ops email:   http://localhost:$${MAIL_UI_PORT:-8425}"; \
	if command -v open >/dev/null; then open "$$url"; elif command -v xdg-open >/dev/null; then xdg-open "$$url"; fi

## mail: print where the ops and TechOps emails are (mailpit)
mail:
	@echo "http://localhost:$${MAIL_UI_PORT:-8425}"

## tunnel-url: print the public address Linear's webhook goes to (it changes each time the tunnel starts)
tunnel-url:
	@$(TOOLS) /repo/linear/tunnel.py

## down: pause: turn the Linear webhook off and stop everything (all data is kept; make demo resumes)
down:
	-$(TOOLS) /repo/linear/pause.py
	$(COMPOSE) --profile tools down

## reset: delete the demo's Linear team (with its issues) and webhook, and all local data
reset:
	$(TOOLS) /repo/linear/destroy.py
	$(COMPOSE) --profile tools down -v
	rm -rf .state

## logs: follow every listener copy's logs
logs:
	$(COMPOSE) logs -f listener-app listener tunnel

## agent-logs: follow what the listener copies and agent runs are doing (claims, model calls, posted plans)
agent-logs:
	$(COMPOSE) logs -f listener-app | grep --line-buffered -v '/health'

## test: unit tests, the parity cases, and claim tests against the coordination database (no Linear needed)
test:
	$(COMPOSE) build listener-app
	$(COMPOSE) up -d --wait coord-db
	$(COMPOSE) run --rm --no-deps -T -e LLM_MODE=stub -v ./tests:/srv/tests -v ../shared:/srv/shared:ro -v ../generator:/srv/generator:ro \
		-v ../stories:/srv/stories:ro -v ./linear:/srv/linear:ro --entrypoint sh listener-app \
		-c "pip install -q --root-user-action=ignore -r app/requirements-dev.txt && python -m pytest -q -p no:cacheprovider tests/unit tests/integration"

## smoke-linear: check the Linear setup: logins, team, states, labels, the agent app's access, the webhook
smoke-linear:
	python3 tests/smoke/linear_smoke.py

## smoke-stack: check the running stack: listener copies, schema, signed webhooks through the tunnel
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

## metrics: check the success criteria against what has happened so far (Linear history and the coordination database)
metrics:
	python3 scripts/metrics.py

.env:
	@echo "No .env yet: copying .env.example. Fill in the Linear keys and ANTHROPIC_API_KEY, then run make demo again."
	@cp .env.example .env
	@exit 1
