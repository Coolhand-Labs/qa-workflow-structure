# Everything the demo needs to drive Azure, so the host needs only Docker and make:
# the Azure CLI, Terraform, kubectl and kubelogin (Entra sign-in to the cluster),
# plus Python for the Jira Cloud setup tooling.
FROM mcr.microsoft.com/azure-cli:2.91.0

ARG TERRAFORM_VERSION=1.16.6
ARG KUBECTL_VERSION=v1.36.6
ARG KUBELOGIN_VERSION=v0.2.21
ARG TARGETARCH

RUN tdnf install -y unzip ca-certificates && tdnf clean all \
 && arch="${TARGETARCH:-amd64}" \
 && curl -fsSL -o /tmp/tf.zip "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_${arch}.zip" \
 && unzip -o /tmp/tf.zip terraform -d /usr/local/bin \
 && curl -fsSL -o /usr/local/bin/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl" \
 && chmod +x /usr/local/bin/kubectl \
 && curl -fsSL -o /tmp/kl.zip "https://github.com/Azure/kubelogin/releases/download/${KUBELOGIN_VERSION}/kubelogin-linux-${arch}.zip" \
 && unzip -o -j /tmp/kl.zip "bin/linux_${arch}/kubelogin" -d /usr/local/bin \
 && rm -f /tmp/*.zip \
 && terraform version && kubectl version --client && kubelogin --version

WORKDIR /demo
