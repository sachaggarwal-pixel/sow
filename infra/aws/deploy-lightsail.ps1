<#
.SYNOPSIS
  Deploy the SOW Generator web API to an AWS Lightsail container service.

.DESCRIPTION
  1. Creates the container service if missing (power micro, 1 node), with access to private ECR.
  2. Lets that service pull from the ECR repository (repository policy for its puller role).
  3. Deploys the image for one commit with the login settings, and waits until it is healthy.
  Prints the public HTTPS URL.

  Login settings are read from the environment or from sow\.env:
    SOW_WEB_USERNAME, SOW_WEB_PASSWORD_HASH  (create with: sow web hash-password --generate)
    ANTHROPIC_API_KEY                        (optional; without it analysis returns 503)

  WARNING: Lightsail containers have no persistent disk. Every redeploy starts with an
  empty knowledge base and no projects. Use a persistent store before relying on it.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File infra\aws\deploy-lightsail.ps1
  powershell -ExecutionPolicy Bypass -File infra\aws\deploy-lightsail.ps1 -ImageTag <commit-sha>
#>
param(
    [string]$ImageTag = "",
    [string]$Region = "ap-south-1",
    [string]$ServiceName = "sow-agent",
    [string]$Power = "micro",
    [string]$EcrRepository = "sow-generator",
    [int]$TimeoutMinutes = 15
)

$ErrorActionPreference = "Stop"
$env:AWS_PAGER = ""
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")

$aws = (Get-Command aws -ErrorAction SilentlyContinue).Source
if (-not $aws) { $aws = "C:\Program Files\Amazon\AWSCLIV2\aws.exe" }
if (-not (Test-Path $aws)) { throw "AWS CLI v2 not found." }

function Invoke-Aws {
    $out = & $aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args[0..1] -join ' ') failed (exit $LASTEXITCODE)" }
    return $out
}
function Test-Aws {
    $ErrorActionPreference = "Continue"
    & $aws @args *> $null
    return ($LASTEXITCODE -eq 0)
}
function Get-Setting([string]$name) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if ($value) { return $value }
    $envFile = Join-Path $root ".env"
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match "^\s*$name\s*=\s*(.+?)\s*$") { return $Matches[1].Trim('"').Trim("'") }
        }
    }
    return $null
}
$work = Join-Path ([System.IO.Path]::GetTempPath()) "sow-lightsail-deploy"
New-Item -ItemType Directory -Force $work | Out-Null
function Write-Json([string]$name, $object) {
    $path = Join-Path $work $name
    [System.IO.File]::WriteAllText($path, ($object | ConvertTo-Json -Depth 10), (New-Object System.Text.UTF8Encoding($false)))
    return "file://$path"
}
function Get-Service {
    $json = Invoke-Aws lightsail get-container-services --service-name $ServiceName --region $Region --output json
    return ($json | Out-String | ConvertFrom-Json).containerServices[0]
}

$username = Get-Setting "SOW_WEB_USERNAME"
$passwordHash = Get-Setting "SOW_WEB_PASSWORD_HASH"
if (-not $username -or -not $passwordHash) {
    throw "Set SOW_WEB_USERNAME and SOW_WEB_PASSWORD_HASH (in sow\.env). Create a hash with: sow web hash-password --generate"
}
$anthropicKey = Get-Setting "ANTHROPIC_API_KEY"

if (-not $ImageTag) { $ImageTag = (git -C $root rev-parse HEAD).Trim() }
$account = Invoke-Aws sts get-caller-identity --query Account --output text
$image = "${account}.dkr.ecr.${Region}.amazonaws.com/${EcrRepository}:${ImageTag}"
if (-not (Test-Aws ecr describe-images --repository-name $EcrRepository --region $Region --image-ids imageTag=$ImageTag)) {
    throw "Image tag $ImageTag is not in ECR yet. Push to main and wait for the CI publish job."
}
Write-Host "Image: $image"

# 1. Container service
if (Test-Aws lightsail get-container-services --service-name $ServiceName --region $Region) {
    Write-Host "[skip] Container service $ServiceName exists"
} else {
    Invoke-Aws lightsail create-container-service --service-name $ServiceName --power $Power --scale 1 --region $Region `
        --private-registry-access "ecrImagePullerRole={isActive=true}" | Out-Null
    Write-Host "[ok]   Container service $ServiceName created ($Power, 1 node)"
}
$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
while ((Get-Service).state -in @("PENDING", "UPDATING")) {
    if ((Get-Date) -gt $deadline) { throw "Timed out waiting for the container service." }
    Start-Sleep 10
}
$svc = Get-Service
if (-not $svc.privateRegistryAccess.ecrImagePullerRole.isActive) {
    Invoke-Aws lightsail update-container-service --service-name $ServiceName --region $Region `
        --private-registry-access "ecrImagePullerRole={isActive=true}" | Out-Null
    while ((Get-Service).state -eq "UPDATING") { Start-Sleep 10 }
    $svc = Get-Service
}
$principal = $svc.privateRegistryAccess.ecrImagePullerRole.principalArn
if (-not $principal) { throw "Lightsail did not return an ECR puller principal." }

# 2. Allow the service to pull from ECR
$policy = @{
    Version   = "2012-10-17"
    Statement = @(@{
        Sid       = "AllowLightsailPull"
        Effect    = "Allow"
        Principal = @{ AWS = $principal }
        Action    = @("ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer")
    })
}
Invoke-Aws ecr set-repository-policy --repository-name $EcrRepository --region $Region --policy-text (Write-Json "ecr-policy.json" $policy) | Out-Null
Write-Host "[ok]   ECR pull access for the Lightsail service"

# 3. Deploy
$environment = @{ SOW_WEB_USERNAME = $username; SOW_WEB_PASSWORD_HASH = $passwordHash; SOW_LOG_LEVEL = "INFO" }
if ($anthropicKey) { $environment["ANTHROPIC_API_KEY"] = $anthropicKey }
$containers = @{ app = @{ image = $image; environment = $environment; ports = @{ "8000" = "HTTP" } } }
$endpoint = @{
    containerName = "app"; containerPort = 8000
    healthCheck = @{ path = "/health"; successCodes = "200"; intervalSeconds = 30; timeoutSeconds = 5;
                     healthyThreshold = 2; unhealthyThreshold = 3 }
}
Invoke-Aws lightsail create-container-service-deployment --service-name $ServiceName --region $Region `
    --containers (Write-Json "containers.json" $containers) --public-endpoint (Write-Json "endpoint.json" $endpoint) | Out-Null
Remove-Item -Recurse -Force $work
Write-Host "[ok]   Deployment started; waiting for it to become active..."

$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
do {
    Start-Sleep 15
    $svc = Get-Service
    $next = $svc.nextDeployment
    if ($next -and $next.state -eq "FAILED") { throw "Deployment failed. See the Lightsail console logs for $ServiceName." }
    if ((Get-Date) -gt $deadline) { throw "Timed out waiting for the deployment." }
} while ($next -or $svc.state -ne "RUNNING" -or $svc.currentDeployment.containers.app.image -notlike "*$ImageTag")

$url = $svc.url.TrimEnd("/")
Write-Host ""
Write-Host "Live: $url"
Write-Host "API docs: $url/docs   (log in as $username)"
if (-not $anthropicKey) { Write-Host "Note: ANTHROPIC_API_KEY not set; analysis and policy extraction return 503." }
