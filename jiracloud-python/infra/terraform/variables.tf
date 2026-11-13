variable "subscription_id" {
  description = "The Azure subscription the demo runs in (AZURE_SUBSCRIPTION_ID in .env)."
  type        = string
}

variable "location" {
  description = "Azure region. It must offer the model below as a Global Standard deployment."
  type        = string
  default     = "eastus2"
}

variable "name" {
  description = "Prefix for every resource name; a random suffix keeps names unique."
  type        = string
  default     = "qa-demo"
}

variable "node_size" {
  description = "VM size of the cluster's one node pool."
  type        = string
  default     = "Standard_D4s_v5"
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
