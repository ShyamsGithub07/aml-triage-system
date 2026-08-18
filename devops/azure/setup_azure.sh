#!/bin/bash
# ── Azure Infrastructure Setup Script ────────────────────────────
# Run this ONCE to create all Azure resources.
# After this, CI/CD handles all future deployments automatically.
#
# Prerequisites:
#   brew install azure-cli
#   az login

set -e  # exit on any error

# ── Config — change these ─────────────────────────────────────────
RESOURCE_GROUP="aml-triage-rg"
LOCATION="uksouth"
ACR_NAME="amltriage"
ENV_NAME="aml-env"
APP_NAME="aml-triage-api"
POSTGRES_SERVER="aml-postgres"
DB_NAME="aml_db"
DB_USER="aml_user"

echo "======================================================"
echo "  AML Triage — Azure Infrastructure Setup"
echo "======================================================"

# Step 1 — Create Resource Group
echo "[1/7] Creating resource group..."
az group create \
  --name     "$RESOURCE_GROUP" \
  --location "$LOCATION"

# Step 2 — Create Azure Container Registry
echo "[2/7] Creating Container Registry..."
az acr create \
  --resource-group "$RESOURCE_GROUP" \
  --name           "$ACR_NAME" \
  --sku            Basic \
  --admin-enabled  true

# Step 3 — Create Container Apps Environment
echo "[3/7] Creating Container Apps environment..."
az containerapp env create \
  --name           "$ENV_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --location       "$LOCATION"

# Step 4 — Create Azure Database for PostgreSQL
echo "[4/7] Creating PostgreSQL server..."
az postgres flexible-server create \
  --resource-group "$RESOURCE_GROUP" \
  --name           "$POSTGRES_SERVER" \
  --location       "$LOCATION" \
  --admin-user     "$DB_USER" \
  --admin-password "$(openssl rand -base64 32)" \
  --sku-name       Standard_B1ms \
  --tier           Burstable \
  --storage-size   32 \
  --version        16

# Create database
az postgres flexible-server db create \
  --resource-group  "$RESOURCE_GROUP" \
  --server-name     "$POSTGRES_SERVER" \
  --database-name   "$DB_NAME"

# Step 5 — Store secrets in Azure Key Vault
echo "[5/7] Storing secrets in Key Vault..."
VAULT_NAME="aml-triage-vault"
az keyvault create \
  --name           "$VAULT_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --location       "$LOCATION"

# Store DB connection details as secrets
az keyvault secret set --vault-name "$VAULT_NAME" --name "db-host"     --value "$POSTGRES_SERVER.postgres.database.azure.com"
az keyvault secret set --vault-name "$VAULT_NAME" --name "db-user"     --value "$DB_USER"
az keyvault secret set --vault-name "$VAULT_NAME" --name "pseudo-salt" --value "$(openssl rand -hex 16)"

echo "  ⚠️  db-password secret needs to be set manually:"
echo "  az keyvault secret set --vault-name $VAULT_NAME --name db-password --value YOUR_PASSWORD"

# Step 6 — Set up GitHub Actions secrets
echo "[6/7] GitHub Actions secrets needed:"
echo "  Add these to your GitHub repo → Settings → Secrets:"
echo ""
ACR_LOGIN=$(az acr show --name "$ACR_NAME" --query loginServer -o tsv)
SUBSCRIPTION=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
echo "  ACR_LOGIN_SERVER:      $ACR_LOGIN"
echo "  AZURE_SUBSCRIPTION_ID: $SUBSCRIPTION"
echo "  AZURE_TENANT_ID:       $TENANT"
echo "  AZURE_CLIENT_ID:       (from service principal — see step below)"
echo ""
echo "  Create service principal:"
echo "  az ad sp create-for-rbac --name aml-triage-sp --role contributor \\"
echo "    --scopes /subscriptions/$SUBSCRIPTION/resourceGroups/$RESOURCE_GROUP \\"
echo "    --sdk-auth"

# Step 7 — Initial container app (placeholder — CI/CD handles updates)
echo "[7/7] Creating initial Container App..."
az containerapp create \
  --name           "$APP_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --environment    "$ENV_NAME" \
  --image          "mcr.microsoft.com/azuredocs/containerapps-helloworld:latest" \
  --target-port    8000 \
  --ingress        external \
  --min-replicas   1 \
  --max-replicas   3

echo ""
echo "======================================================"
echo "  Setup complete!"
echo "  Next: push code to GitHub main branch"
echo "  CI/CD will automatically build + deploy"
echo "  API will be live at:"
az containerapp show \
  --name           "$APP_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --query           "properties.configuration.ingress.fqdn" \
  --output          tsv 2>/dev/null || echo "  (URL available after first deployment)"
echo "======================================================"
