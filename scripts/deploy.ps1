# Deploy Revive to Cloud Run (asia-south1). Secrets must exist (scripts/create_secrets.py).
param(
  [string]$Project = "project-933b711f-d7ac-412f-9ec",
  [string]$Region = "asia-south1",
  [string]$PublicUrl = ""
)
$envVars = "EVAL_HOOKS_ENABLED=true,WORKERS_ENABLED=true,LLM_MODEL=gpt-6-luna,LLM_ENABLED=true"
if ($PublicUrl) { $envVars += ",PUBLIC_BASE_URL=$PublicUrl" }
gcloud run deploy revive --source . --region $Region --project $Project `
  --allow-unauthenticated --min-instances 1 --max-instances 1 --no-cpu-throttling `
  --cpu 1 --memory 1Gi --timeout 300 --concurrency 80 `
  --set-secrets "OPENAI_API_KEY=revive-openai-api-key:latest,APP_SECRET=revive-app-secret:latest,OPS_PASSWORD=revive-ops-password:latest,TMS_API_KEY=revive-tms-pilot-key:latest" `
  --set-env-vars $envVars --quiet
