variable "subscription_id" {
  description = "Target Azure subscription id."
  type        = string
}

variable "project" {
  description = "Short lowercase project slug used in resource names."
  type        = string
  default     = "teamagent"

  validation {
    condition     = can(regex("^[a-z0-9]{3,12}$", var.project))
    error_message = "project must be 3-12 lowercase letters or digits."
  }
}

variable "environment" {
  description = "Deployment environment name (dev, test, prod)."
  type        = string
  default     = "dev"
}

variable "location" {
  description = "Azure region."
  type        = string
  default     = "northeurope"
}

variable "api_image" {
  description = "Container image for the API. Replace after the first image push to the registry."
  type        = string
  default     = "mcr.microsoft.com/k8se/quickstart:latest"
}

variable "worker_image" {
  description = "Container image for the worker."
  type        = string
  default     = "mcr.microsoft.com/k8se/quickstart:latest"
}

variable "postgres_sku" {
  description = "PostgreSQL Flexible Server SKU."
  type        = string
  default     = "B_Standard_B1ms"
}

variable "postgres_version" {
  description = "PostgreSQL major version."
  type        = string
  default     = "16"
}

variable "jwt_issuer" {
  description = "Expected issuer of inbound bearer tokens from the chat platform gateway."
  type        = string
}

variable "jwt_audience" {
  description = "Expected audience of inbound bearer tokens."
  type        = string
  default     = "persistent-team-agent"
}

variable "jwks_json" {
  description = "Public JSON Web Key Set used to validate inbound tokens."
  type        = string
  sensitive   = true
}

variable "bot_id" {
  description = "Platform identifier of the agent's bot account."
  type        = string
}

variable "enable_service_bus" {
  description = "Provision a Service Bus namespace for a broker-backed WorkQueue adapter (see ADR 0003)."
  type        = bool
  default     = false
}

variable "tags" {
  description = "Tags applied to every resource."
  type        = map(string)
  default = {
    workload = "persistent-team-agent"
    managed  = "terraform"
  }
}
