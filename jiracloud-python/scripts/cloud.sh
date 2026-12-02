#!/usr/bin/env bash
# Drives Azure and Jira Cloud for the Makefile. Runs inside the tools container
# (tools/Dockerfile), with your Azure CLI login from this machine (make login) and
# the Terraform state and kubeconfig in .state/. Usage: scripts/cloud.sh <command>; see `make help`.
set -euo pipefail
cd "$(dirname "$0")/.."

STATE_DIR=${STATE_DIR:-$PWD/.state}
TF="terraform -chdir=infra/terraform"
export TF_VAR_subscription_id=${AZURE_SUBSCRIPTION_ID:-}
export TF_VAR_location=${AZURE_LOCATION:-centralus}
export TF_VAR_node_size=${AKS_NODE_SIZE:-Standard_D2as_v6}
export TF_VAR_model_name=${AGENT_MODEL:-gpt-5}
export TF_VAR_model_version=${AGENT_MODEL_VERSION:-2025-08-07}

say() { printf '\n==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

require_env() {
  for name in "$@"; do
    [ -n "${!name:-}" ] || die "$name isn't set in .env (see .env.example)"
  done
}

require_login() {
  az account show >/dev/null 2>&1 || die "not logged in to Azure: run make login"
  require_env AZURE_SUBSCRIPTION_ID
  az account set --subscription "$AZURE_SUBSCRIPTION_ID"
}

tf_init() {
  mkdir -p "$STATE_DIR/terraform"
  $TF init -input=false -upgrade=false -backend-config="path=$STATE_DIR/terraform/terraform.tfstate" >/dev/null
}

out() { $TF output -raw "$1"; }
have_outputs() { [ -s "$STATE_DIR/terraform/terraform.tfstate" ] && $TF output -raw aks_name >/dev/null 2>&1; }

# make down stops the cluster (the database runs in it); Terraform and kubectl need it running.
resume() {
  have_outputs || return 0
  local rg aks
  rg=$(out resource_group); aks=$(out aks_name)
  if [ "$(az aks show -g "$rg" -n "$aks" --query powerState.code -o tsv 2>/dev/null)" = "Stopped" ]; then
    say "Starting the AKS cluster (a few minutes)"
    az aks start -g "$rg" -n "$aks"
  fi
}

credentials() {
  az aks get-credentials -g "$(out resource_group)" -n "$(out aks_name)" --overwrite-existing --file "$KUBECONFIG" >/dev/null
  kubelogin convert-kubeconfig -l azurecli --kubeconfig "$KUBECONFIG"
}

# Key Vault: the Jira service account's token and email, the Coolhand key, and the
# webhook secret and database password (each generated once). New role assignments
# can take a minute to apply.
secrets() {
  local kv; kv=$(out key_vault_name)
  set_secret() {
    for _ in $(seq 1 30); do
      az keyvault secret set --vault-name "$kv" -n "$1" --value "$2" -o none 2>/dev/null && return 0
      sleep 10
    done
    die "couldn't write $1 to Key Vault $kv"
  }
  say "Writing the demo's secrets to Key Vault $kv"
  set_secret jira-agent-token "$JIRA_AGENT_TOKEN"
  set_secret jira-agent-email "$JIRA_AGENT_EMAIL"
  set_secret coolhand-api-key "${COOLHAND_API_KEY:-none}"
  local generated
  for generated in webhook-secret coord-db-password; do
    if ! az keyvault secret show --vault-name "$kv" -n "$generated" -o none 2>/dev/null; then
      set_secret "$generated" "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    fi
  done
}

webhook_secret() { az keyvault secret show --vault-name "$(out key_vault_name)" -n webhook-secret --query value -o tsv; }

build() {
  say "Building the agent image in Azure Container Registry"
  ./scripts/build-context.sh >/dev/null
  local tag image
  tag=$(date -u +%Y%m%d%H%M%S)
  image="$(out acr_login_server)/qa-agent:$tag"
  az acr build -r "$(out acr_name)" -t "qa-agent:$tag" -f app/Dockerfile --platform linux/amd64 "$STATE_DIR/build" -o none
  echo "$image" > "$STATE_DIR/image"
  echo "$image"
}

manifest_env() {
  export NAMESPACE SERVICE_ACCOUNT AGENT_CLIENT_ID KEY_VAULT_NAME TENANT_ID \
    JIRA_API_URL JIRA_PROJECT_KEY FOUNDRY_ENDPOINT AGENT_MODEL AGENT_EFFORT LLM_MODE COOLHAND_SILENT IMAGE DNS_LABEL INGRESS_HOST
  NAMESPACE=$(out namespace); SERVICE_ACCOUNT=$(out service_account)
  AGENT_CLIENT_ID=$(out agent_client_id); KEY_VAULT_NAME=$(out key_vault_name); TENANT_ID=$(out tenant_id)
  FOUNDRY_ENDPOINT=$(out foundry_endpoint); AGENT_MODEL=$(out model_deployment)
  DNS_LABEL=$(out dns_label); INGRESS_HOST=$(out ingress_host)
  JIRA_PROJECT_KEY=${JIRA_PROJECT_KEY:-QA}; AGENT_EFFORT=${AGENT_EFFORT:-high}; LLM_MODE=${LLM_MODE:-foundry}; COOLHAND_SILENT=${COOLHAND_SILENT:-true}
  JIRA_API_URL=https://api.atlassian.com/ex/jira/$(cd jira/bootstrap && python3 -c 'import cloud_http; print(cloud_http.cloud_id())')
  IMAGE=$(cat "$STATE_DIR/image")
}

deploy() {
  [ -s "$STATE_DIR/image" ] || build >/dev/null
  manifest_env
  say "Deploying to AKS ($IMAGE)"
  python3 scripts/render.py deploy/k8s/namespace.yaml deploy/k8s/secrets.yaml deploy/k8s/postgres.yaml \
      deploy/k8s/app.yaml deploy/k8s/mailpit.yaml | kubectl apply -f -
  kubectl -n "$NAMESPACE" rollout status statefulset/coord-db --timeout=600s
  # The routing add-on's default controller holds a public IP and 500m of CPU that nothing
  # uses. Terraform turns it off (default_nginx_controller = "None"), but a cluster that
  # already had it keeps the resource until it's deleted.
  kubectl delete nginxingresscontroller default --ignore-not-found
  # The ingress controller and certificate resources need their CRDs, which arrive with the add-ons.
  for _ in $(seq 1 30); do
    python3 scripts/render.py deploy/k8s/ingress.yaml | kubectl apply -f - && break
    sleep 10
  done
  kubectl -n "$NAMESPACE" rollout status deployment/listener-app --timeout=600s
  say "Waiting for the Let's Encrypt certificate for $INGRESS_HOST"
  kubectl -n "$NAMESPACE" wait certificate/listener-tls --for=condition=Ready --timeout=900s
  for _ in $(seq 1 60); do
    # Until nginx loads the new certificate it serves a self-signed one, so the first tries can fail.
    curl -fsS "https://$INGRESS_HOST/health" 2>/dev/null && echo && return 0
    sleep 5
  done
  die "https://$INGRESS_HOST/health isn't answering"
}

bootstrap() {
  require_env JIRA_SITE JIRA_ADMIN_EMAIL JIRA_ADMIN_TOKEN JIRA_AGENT_EMAIL JIRA_AGENT_TOKEN
  say "Configuring Jira Cloud"
  WEBHOOK_URL="https://$(out ingress_host)/jira/webhook" WEBHOOK_SECRET=$(webhook_secret) \
    REPO_ROOT=/repo python3 -u jira/bootstrap/bootstrap.py
}

cmd_up() {
  require_env JIRA_SITE JIRA_ADMIN_EMAIL JIRA_ADMIN_TOKEN JIRA_AGENT_EMAIL JIRA_AGENT_TOKEN
  require_login
  tf_init
  resume
  say "Applying Terraform (the first run takes about 15 minutes)"
  $TF apply -input=false -auto-approve
  credentials
  secrets
  [ -s "$STATE_DIR/image" ] || build >/dev/null
  deploy
  bootstrap
  say "Ready"
  echo "Webhook:  https://$(out ingress_host)/jira/webhook"
  echo "Health:   https://$(out ingress_host)/health"
  echo "Board:    $(python3 -c 'import json; print(json.load(open("'"$STATE_DIR"'/jira.json"))["board_url"])')"
  echo "Mail:     make mail, then http://localhost:${MAIL_UI_PORT:-8325}"
}

cmd_deploy() {
  require_login; tf_init; credentials
  build >/dev/null
  deploy
}

cmd_bootstrap() { require_login; tf_init; bootstrap; }

# What make demo's Terraform step would change, without changing anything. Before the
# first make demo it lists everything that would be created.
cmd_plan() {
  require_login; tf_init
  local refresh=true
  if have_outputs && [ "$(az aks show -g "$(out resource_group)" -n "$(out aks_name)" \
      --query powerState.code -o tsv 2>/dev/null)" = "Stopped" ]; then
    # Terraform can't read cert-manager's Helm release from a stopped cluster.
    echo "The cluster is stopped (make down), so this compares against the last recorded state" \
         "instead of reading the live resources. make demo starts it first."
    refresh=false
  fi
  $TF plan -input=false -refresh=$refresh
}

cmd_down() {
  require_login; tf_init
  have_outputs || { echo "Nothing deployed."; return 0; }
  python3 jira/bootstrap/pause.py || echo "(couldn't pause the Jira webhook; continuing)"
  local rg; rg=$(out resource_group)
  credentials
  kubectl -n "$(out namespace)" scale deployment/listener-app --replicas=0 || true
  say "Stopping the AKS cluster, with the database in it (everything is kept; make demo resumes)"
  az aks stop -g "$rg" -n "$(out aks_name)" || true
}

cmd_reset() {
  require_login; tf_init
  python3 jira/bootstrap/destroy.py || echo "(Jira cleanup incomplete; see above)"
  if have_outputs; then
    # The cluster goes with everything else, cert-manager with it; Helm needn't reach a stopped cluster.
    $TF state rm -backup="$STATE_DIR/terraform/state-rm.backup" helm_release.cert_manager >/dev/null 2>&1 || true
    say "Destroying the Azure resources (about 10 minutes)"
    $TF destroy -input=false -auto-approve
  fi
}

cmd_kubectl() { require_login; tf_init; credentials; kubectl -n "$(out namespace)" "$@"; }

cmd_mail() {
  require_login; tf_init; credentials
  echo "Mail: http://localhost:${MAIL_UI_PORT:-8325}  (Ctrl-C to stop)"
  kubectl -n "$(out namespace)" port-forward --address 0.0.0.0 svc/mailpit "${MAIL_UI_PORT:-8325}:8025"
}

cmd_story() {
  [ -n "${1:-}" ] || die "usage: make story FILE=stories/<name>.md"
  REPO_ROOT=/repo python3 -u jira/bootstrap/create_story.py "/repo/$1"
}

cmd_outputs() { tf_init; $TF output -json; }

# The smoke tests, drills and metrics: a Python script with the cluster signed in and the
# demo's names exported (tests/smoke/kit.py reads them).
cmd_run() {
  require_login; tf_init
  have_outputs || die "nothing deployed yet: run make demo"
  credentials
  export NAMESPACE INGRESS_HOST KEY_VAULT_NAME
  NAMESPACE=$(out namespace); INGRESS_HOST=$(out ingress_host); KEY_VAULT_NAME=$(out key_vault_name)
  python3 -u "$@"
}

command=${1:-}; shift || true
case "$command" in
  up|plan|deploy|bootstrap|down|reset|mail|story|outputs|kubectl|run) "cmd_$command" "$@" ;;
  *) die "unknown command '$command'" ;;
esac
