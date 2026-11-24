.PHONY: help test

## help: the demos live in their own directories; run their commands from there
help:
	@echo "Five demos, each run from its own directory:"
	@echo "  cd jira-python && make demo        Jira + Python"
	@echo "  cd azuredevops-java && make demo   Azure DevOps + Java"
	@echo "  cd jira-csharp && make demo        Jira + C#"
	@echo "  cd jiracloud-python && make demo   Jira Cloud + Python on AKS + Azure AI Foundry"
	@echo "  cd linear-python && make demo      Linear + Python"
	@echo "From here: make test runs every demo's tests (free, no Jira, Azure DevOps, Azure or Linear needed)."

## test: every demo's tests, including the parity cases the other agents are checked against
test:
	$(MAKE) -C jira-python test
	$(MAKE) -C azuredevops-java test
	$(MAKE) -C jira-csharp test
	$(MAKE) -C jiracloud-python test
	$(MAKE) -C linear-python test
