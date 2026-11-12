.PHONY: help test

## help: the demos live in their own directories; run their commands from there
help:
	@echo "Three demos, each run from its own directory:"
	@echo "  cd jira-python && make demo        Jira + Python"
	@echo "  cd azuredevops-java && make demo   Azure DevOps + Java"
	@echo "  cd jira-csharp && make demo        Jira + C#"
	@echo "From here: make test runs every demo's tests (free, no Jira or Azure DevOps needed)."

## test: every demo's tests, including the parity cases the Java and C# agents are checked against
test:
	$(MAKE) -C jira-python test
	$(MAKE) -C azuredevops-java test
	$(MAKE) -C jira-csharp test
