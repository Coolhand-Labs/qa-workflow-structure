variable "subscription_id" {
  description = "The Azure subscription the demo runs in (AZURE_SUBSCRIPTION_ID in .env)."
  type        = string
}

variable "location" {
  description = "Azure region. It must offer the model below as a Global Standard deployment, and let the subscription create a Burstable PostgreSQL server (eastus2 and eastus often don't)."
  type        = string
  default     = "centralus"
}

variable "name" {
  description = "Prefix for every resource name; a random suffix keeps names unique."
  type        = string
  default     = "qa-demo"
}

variable "node_size" {
  description = "VM size of the cluster's one node pool (AKS_NODE_SIZE in .env). It must be offered by AKS in the region and have vCPU quota there (az vm list-usage); new subscriptions often have no DSv5 quota, and AKS refuses v4 sizes in some regions. Upgrades add one surge node, so the family's quota needs twice the vCPUs."
  type        = string
  default     = "Standard_D2as_v6"
}

variable "node_os_disk_gb" {
  description = "The node's OS disk. AKS's default is 128 GB of Premium SSD (about $20 a month); 64 GB holds the system images and the demo's with room to spare."
  type        = number
  default     = 64
}

variable "node_count" {
  type    = number
  default = 1
}

variable "model_name" {
  description = "The OpenAI model Foundry deploys (AGENT_MODEL in .env)."
  type        = string
  default     = "gpt-5"
}

variable "model_version" {
  description = "The model's version in the Foundry catalog."
  type        = string
  default     = "2025-08-07"
}

variable "model_capacity" {
  description = "Deployment capacity, in thousands of tokens per minute."
  type        = number
  default     = 100
}
