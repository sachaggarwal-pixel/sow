<#
.SYNOPSIS
  One-time AWS setup for the SOW Generator CI/CD pipeline (GitHub Actions -> Amazon ECR).

.DESCRIPTION
  Creates, only if missing:
    1. The GitHub OIDC identity provider (lets GitHub Actions sign in without stored keys).
    2. IAM role "sow-github-ci", trusted ONLY by the main branch of the given GitHub repo.
    3. An inline policy allowing that role to push images to ONE ECR repository, nothing else.
    4. The ECR repository: immutable tags, scan on push, AES-256 encryption, lifecycle policy.
  Safe to re-run: existing resources are left as they are (the role's trust and push
  policies are re-applied so they always match this script).

  Run it yourself with credentials that can manage IAM and ECR. It prints the values to
  set as GitHub repository variables at the end. It never reads or prints secret keys.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File infra\aws\setup.ps1
#>
param(
    [string]$Region = "ap-south-1",
    [string]$GitHubRepo = "sachaggarwal-pixel/sow",
    [string]$Branch = "main",
    [string]$RoleName = "sow-github-ci",
    [string]$EcrRepository = "sow-generator",
    # OIDC subject prefix GitHub puts in its tokens. Repos using immutable subjects send
    # "repo:<owner>@<owner-id>/<repo>@<repo-id>"; read it with the GitHub CLI if not given.
    [string]$SubjectPrefix = ""
)

$ErrorActionPreference = "Stop"
$env:AWS_PAGER = ""

$aws = (Get-Command aws -ErrorAction SilentlyContinue).Source
if (-not $aws) { $aws = "C:\Program Files\Amazon\AWSCLIV2\aws.exe" }
if (-not (Test-Path $aws)) { throw "AWS CLI v2 not found. Install it or add it to PATH." }

function Invoke-Aws {
    # Runs the AWS CLI; throws on failure so the script stops at the first error.
    $out = & $aws @args
    if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed (exit $LASTEXITCODE)" }
    return $out
}

function Test-Aws {
    # Returns $true if the command succeeds (used for "does it exist?" checks).
    # Windows PowerShell 5.1 turns native stderr into an error record, which "Stop"
    # would make fatal; a "not found" answer is expected here, so relax it locally.
    $ErrorActionPreference = "Continue"
    & $aws @args *> $null
    return ($LASTEXITCODE -eq 0)
}

$work = Join-Path ([System.IO.Path]::GetTempPath()) "sow-aws-setup"
New-Item -ItemType Directory -Force $work | Out-Null
function Write-Json([string]$name, [string]$json) {
    $path = Join-Path $work $name
    # UTF-8 without BOM: the AWS CLI rejects a BOM in file:// documents.
    [System.IO.File]::WriteAllText($path, $json, (New-Object System.Text.UTF8Encoding($false)))
    return "file://$path"
}

if (-not $SubjectPrefix) {
    $gh = (Get-Command gh -ErrorAction SilentlyContinue).Source
    if (-not $gh -and (Test-Path "C:\Program Files\GitHub CLI\gh.exe")) { $gh = "C:\Program Files\GitHub CLI\gh.exe" }
    if ($gh) {
        $SubjectPrefix = & $gh api "repos/$GitHubRepo/actions/oidc/customization/sub" --jq ".sub_claim_prefix // empty" 2>$null
    }
    if (-not $SubjectPrefix) {
        $SubjectPrefix = "repo:$GitHubRepo"
        Write-Warning "Could not read the OIDC subject format from GitHub; assuming '$SubjectPrefix'. Pass -SubjectPrefix if the role cannot be assumed."
    }
}
$subject = "${SubjectPrefix}:ref:refs/heads/${Branch}"

$account = Invoke-Aws sts get-caller-identity --query Account --output text
Write-Host "AWS account: $account   Region: $Region   Repo: $GitHubRepo ($Branch)"
Write-Host "Trusted OIDC subject: $subject"

# 1. GitHub OIDC provider (global, one per account)
$providerArn = "arn:aws:iam::${account}:oidc-provider/token.actions.githubusercontent.com"
if (Test-Aws iam get-open-id-connect-provider --open-id-connect-provider-arn $providerArn) {
    Write-Host "[skip] OIDC provider exists"
} else {
    Invoke-Aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com | Out-Null
    Write-Host "[ok]   OIDC provider created"
}

# 2. IAM role trusted only by this repo's branch
$trust = @"
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "Federated": "$providerArn" },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": {
        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
        "token.actions.githubusercontent.com:sub": "$subject"
      }
    }
  }]
}
"@
$trustFile = Write-Json "trust.json" $trust
if (Test-Aws iam get-role --role-name $RoleName) {
    Invoke-Aws iam update-assume-role-policy --role-name $RoleName --policy-document $trustFile | Out-Null
    Write-Host "[ok]   Role exists; trust policy re-applied"
} else {
    Invoke-Aws iam create-role --role-name $RoleName --assume-role-policy-document $trustFile `
        --description "GitHub Actions CI for $GitHubRepo ($Branch): push images to ECR $EcrRepository" `
        --max-session-duration 3600 | Out-Null
    Write-Host "[ok]   Role $RoleName created"
}

# 3. Least-privilege push policy for one ECR repository
$repoArn = "arn:aws:ecr:${Region}:${account}:repository/$EcrRepository"
$push = @"
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "EcrLogin", "Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*" },
    { "Sid": "PushToOneRepo", "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"
      ],
      "Resource": "$repoArn" }
  ]
}
"@
Invoke-Aws iam put-role-policy --role-name $RoleName --policy-name ecr-push --policy-document (Write-Json "push.json" $push) | Out-Null
Write-Host "[ok]   Push policy applied (ECR $EcrRepository only)"

# 4. ECR repository
if (Test-Aws ecr describe-repositories --repository-names $EcrRepository --region $Region) {
    Write-Host "[skip] ECR repository exists"
} else {
    Invoke-Aws ecr create-repository --repository-name $EcrRepository --region $Region `
        --image-tag-mutability IMMUTABLE `
        --image-scanning-configuration scanOnPush=true `
        --encryption-configuration encryptionType=AES256 | Out-Null
    Write-Host "[ok]   ECR repository created"
}
$lifecycle = Join-Path $PSScriptRoot "ecr-lifecycle-policy.json"
Invoke-Aws ecr put-lifecycle-policy --repository-name $EcrRepository --region $Region --lifecycle-policy-text "file://$lifecycle" | Out-Null
Write-Host "[ok]   Lifecycle policy applied"

Remove-Item -Recurse -Force $work

$roleArn = Invoke-Aws iam get-role --role-name $RoleName --query Role.Arn --output text
Write-Host ""
Write-Host "Done. Set these GitHub repository variables (Settings > Secrets and variables > Actions > Variables):"
Write-Host "  AWS_ROLE_ARN    = $roleArn"
Write-Host "  AWS_REGION      = $Region"
Write-Host "  ECR_REPOSITORY  = $EcrRepository"
