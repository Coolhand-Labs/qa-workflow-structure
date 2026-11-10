.PHONY: help test

## help: the demos live in their own directories; run their commands from there
help:
	@echo "Two demos, each run from its own directory:"
	@echo "  cd jira-python && make demo        Jira + Python"
	@echo "  cd azuredevops-java && make demo   Azure DevOps + Java"
	@echo "From here: make test runs both demos' tests (free, no Jira or Azure DevOps needed)."

## test: both demos' tests, including the parity cases the Java agent is checked against
test:
	$(MAKE) -C jira-python test
	$(MAKE) -C azuredevops-java test
