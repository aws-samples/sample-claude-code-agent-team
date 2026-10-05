# AWS Security Guidelines

All agents MUST follow these when creating, configuring, or reviewing AWS resources.

## A Source Gate Proves The Repository, Never The Account

`aws ...` verify commands read the **account**; IaC scans, `terraform validate`, linters and exposure gates read the **repository**. Neither is evidence about the other.

- **Never report a security property as verified on the strength of a green source gate.** Name the subject: "`check_no_public_exposure` exits 0" does not imply "the deployed relay is not publicly invocable".
- **A property that holds only by authorship is ungated**: if deleting the line turns no check red, it is documentation.
- **Drift is the normal case**: date every "nothing is exposed" claim and re-measure before relying on it.
- T3 (`testing-standards.md`) is the account check; if it cannot run, say so and mark properties **authored-and-statically-verified-only**, never passing.

## Data Security Implementation Order (S3 checklist)

For S3, a missing Phase 1 control is **Critical**; a missing Phase 2–3 control is **Warning**.

**Phase 1** (blocks task completion):
1. Encryption at rest: `aws <service> describe-<resource> --<id> <value> | jq '.EncryptionConfiguration'` (expect: AWS KMS key ARN)
2. Encryption in transit: bucket policy denying non-TLS via `aws:SecureTransport` (deny when false); `Principal: "*"` in a DENY is AWS-recommended, unlike a wildcard ALLOW: `{"Effect": "Deny", "Principal": "*", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:ListBucket"], "Resource": ["arn:aws:s3:::<your-bucket>/*", "arn:aws:s3:::<your-bucket>"], "Condition": {"Bool": {"aws:SecureTransport": "false"}}}`; verify `aws s3api get-bucket-policy`
3. Block Public Access (unless public access is explicitly documented and justified): `aws s3api put-public-access-block --bucket <name> --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true`; verify `aws s3api get-public-access-block`

**Phase 2** (required for review PASS):
4. Access logging to an audit bucket: `aws s3api put-bucket-logging --bucket <name> --bucket-logging-status file://logging.json`; verify `aws s3api get-bucket-logging`
5. Classification tags: `aws s3api put-bucket-tagging --bucket <name> --tagging 'TagSet=[{Key=data-classification,Value=confidential}]'`; verify `aws s3api get-bucket-tagging`

**Phase 3** (production requirement):
6. Versioning (buckets containing critical data): `aws s3api put-bucket-versioning --bucket <name> --versioning-configuration Status=Enabled`; verify `aws s3api get-bucket-versioning` (expect Status=Enabled for data-classification=confidential|internal)
7. MFA Delete (buckets with sensitive data): `aws s3api put-bucket-versioning --bucket <name> --versioning-configuration Status=Enabled,MFADelete=Enabled --mfa "<device-arn> <code>"`; verify `aws s3api get-bucket-versioning` (expect MFADelete=Enabled for data-classification=confidential)
8. BYOK (customer-managed AWS KMS keys): document key ARNs, rotation schedule, access policies in `.claude/specs/<slug>/kms-key-usage.md`; flag for security review in `review.md`. S3 also needs a documented key management strategy (rotation, access policies) — **Warning** if missing

## Data Security Verification Checklist

For sensitive data: (1) **Encryption at rest** `aws <service> describe-<resource> | jq '.EncryptionConfiguration'` (expect KMS key ARN); (2) **Encryption in transit** TLS 1.2+ via service config or bucket policy; (3) **Key management** documented in `kms-key-usage.md`; (4) **Data classification** `aws <service> get-<resource>-tagging | jq '.TagSet[] | select(.Key=="data-classification")'` (expect tag); (5) **Access logging** `aws <service> get-<resource>-logging` (expect enabled).

## AWS Lambda

- Least-privilege execution role per function, never shared. Verify `aws iam simulate-principal-policy --policy-source-arn <role-arn> --action-names <actions>` (expect Deny for unused actions)
- KMS-encrypt sensitive env vars. Verify `aws lambda get-function-configuration --function-name <name> | jq '.KMSKeyArn'` (expect key ARN)
- In a VPC, security groups restricting outbound traffic. Verify `aws lambda get-function-configuration --function-name <name> | jq '.VpcConfig'` — **`VpcConfig: null` on a deployed function is a Critical**, even if "it doesn't talk to RDS" (no network or identity boundary).
- Invoke only by specific principals. Verify `aws lambda get-policy --function-name <name>` (expect no wildcard principals). `ResourceNotFoundException` = **no policy at all** — refusal by absence, more fragile than an explicit least-privilege grant.
- Set reserved concurrency against runaway invocations. Prefer **no default** on the IaC variable (then supply it everywhere, incl. plan-time test harnesses) and assert the default stays absent.

### Lambda Function URLs — `AWS_IAM` is TWO properties, and gating one is not gating the other

**IAM auth on both halves. `AuthType: NONE` permits unauthenticated callers and is never acceptable.**

| Property | Resource | Controls |
|---|---|---|
| `authorization_type = "AWS_IAM"` | `aws_lambda_function_url` | what the URL demands |
| `lambda:FunctionUrlAuthType: AWS_IAM` condition (Terraform: `function_url_auth_type`) | `aws_lambda_permission` | what the *grant* permits |

They are **independent** — an unconditioned grant authorises whatever the URL's auth type; checking only the URL is a one-property-for-two substitution. Every `aws_lambda_permission` with action `lambda:InvokeFunctionUrl` must carry the condition, and every `aws_lambda_function_url` needs at least one such grant — absent, empty, or any other value is a **Critical**.

- **Removing a public grant is not fixing the auth type.** Both remediations are required.
- **Order matters when remediating live.** Flip `AuthType` only after the conditioned grant is deployed, or no grant remains and every caller breaks; check the account's grants (not source) first.
- **Verify both, against the account:**
  ```bash
  aws lambda get-function-url-config --function-name "$FN" --query 'AuthType' --output text   # expect AWS_IAM
  aws lambda get-policy --function-name "$FN" --query 'Policy' --output text | jq '.Statement[]
      | select(.Action=="lambda:InvokeFunctionUrl")
      | .Condition."StringEquals"."lambda:FunctionUrlAuthType"'                                # expect "AWS_IAM"
  ```

### Reachability is not authorization

- `401`/`403` means the endpoint **answered**: authorization held, reachability did not. A CDN is a route, not a boundary; "exposure only through CloudFront" requires the origin to refuse non-CloudFront callers.
- **An observable unchanged across a remediation cannot distinguish the remediation from its absence** (403 before and after proves nothing); find one that moved (policy absent at the API, `AuthType` changed).

## Amazon DynamoDB

- KMS keys (not AWS owned) for sensitive tables. Verify `aws dynamodb describe-table --table-name <name> | jq '.Table.SSEDescription'` (expect SSEType=KMS with KMSMasterKeyArn)
- PITR on all tables. Verify `aws dynamodb describe-continuous-backups --table-name <name> | jq '.ContinuousBackupsDescription.PointInTimeRecoveryDescription'` (expect PointInTimeRecoveryStatus=ENABLED)
- Fine-grained IAM conditions (`dynamodb:LeadingKeys`, `dynamodb:Attributes`) for row/attribute access; never `dynamodb:*` on production tables
- Classification tags. Verify `aws dynamodb list-tags-of-resource --resource-arn <arn> | jq '.Tags[] | select(.Key=="data-classification")'`
- HTTPS endpoints only (SDK default; verify custom clients)

## Amazon RDS

- KMS encryption at rest, set at creation (cannot be added later). Verify `aws rds describe-db-instances --db-instance-identifier <name> | jq '.DBInstances[0].StorageEncrypted, .DBInstances[0].KmsKeyId'` (expect true with KMS key ARN)
- IAM database auth where supported, else Secrets Manager with automatic rotation. Verify `aws rds describe-db-instances --db-instance-identifier <name> | jq '.DBInstances[0].IAMDatabaseAuthenticationEnabled'`
- Private subnets, not publicly accessible. Verify `aws rds describe-db-instances --db-instance-identifier <name> | jq '.DBInstances[0].PubliclyAccessible'` (expect false)
- Automated backups. Verify `aws rds describe-db-instances --db-instance-identifier <name> | jq '.DBInstances[0].BackupRetentionPeriod'` (expect >= 7)
- TLS via parameter group (`rds.force_ssl=1` PostgreSQL, `require_secure_transport=ON` MySQL). Verify `aws rds describe-db-parameters --db-parameter-group-name <name> | jq '.Parameters[] | select(.ParameterName=="rds.force_ssl")'`
- Classification tags. Verify `aws rds list-tags-for-resource --resource-name <arn> | jq '.TagList[] | select(.Key=="data-classification")'`

## Amazon EBS

- KMS encryption, account default or per volume. Verify `aws ec2 describe-volumes --volume-ids <id> | jq '.Volumes[0].Encrypted, .Volumes[0].KmsKeyId'` (expect true with KMS key ARN)
- All snapshots encrypted. Verify `aws ec2 describe-snapshots --snapshot-ids <id> | jq '.Snapshots[0].Encrypted'`
- Classification tags. Verify `aws ec2 describe-volumes --volume-ids <id> | jq '.Volumes[0].Tags[] | select(.Key=="data-classification")'`

## Amazon API Gateway

- Authorizers (IAM, Cognito, Lambda) on all routes — **Critical** if missing (no unauthenticated endpoint unless explicitly documented)
- Rate + burst throttling on all stages and methods. Verify `aws apigateway get-method-response` or `aws apigatewayv2 get-stage`
- **Warning** if missing: WAF web ACL on public-facing APIs; mTLS for API-to-API with sensitive data; request validators for body, query string, path parameters; access logging to CloudWatch Logs or Firehose — verify `aws apigateway get-stage --rest-api-id <id> --stage-name <stage> | jq '.accessLogSettings'` (expect destination ARN)
- Resource policies restrict by source IP or VPC endpoint for private APIs. Verify `aws apigateway get-rest-api --rest-api-id <id> | jq '.policy'`
- Disable the default `execute-api` endpoint (reachable even behind a custom domain/CDN) unless it is the entry point. Verify `aws apigatewayv2 get-apis --query 'Items[].{Id:ApiId,Disabled:DisableExecuteApiEndpoint}'` (expect `true`) — **Critical** if the design says not publicly reachable and this is `false`
- **HTTP API (v2) has no private endpoint type**; only REST (v1) supports `endpointConfiguration.types = ["PRIVATE"]` + VPC endpoint. Network-level restriction requires REST; budget for the payload change.
- **Payload format is part of the contract**: v1 events carry `resource`/`path`/`httpMethod`, v2 `version`/`routeKey`; a v2-only discriminator 502s every v1 route. On conversion audit every envelope predicate; discriminate on envelope fields only, never the body.

## Aurora DSQL

- IAM auth, never stored passwords; tokens via `aws dsql generate-db-connect-auth-token`; `dsql:DbConnectAdmin` only to required principals — **Critical** if password auth
- At-rest encryption is default (AWS-managed keys); verify for sensitive data
- TLS by default; connection strings use `sslmode=verify-full` — **Critical** if TLS disabled
- VPC endpoints from VPC workloads. Verify `aws ec2 describe-vpc-endpoints --filters Name=service-name,Values=dsql` — **Warning** if over the public internet
- PostgreSQL GRANT/REVOKE for table/column access; never `superuser` for application roles
- Multi-tenant: RLS policies. Verify via `readonly_query`: `SELECT * FROM pg_policies` (expect policies on tenant tables)
- Query logging for compliance; verify the audit trail configuration

## AWS Amplify Gen 2

- Amplify Auth (Cognito) with MFA, password policies, account recovery; verify user pool — **Critical** if auth unenforced on protected routes
- Per-model `@auth` rules; verify owner/group access — **Critical** if publicly readable/writable without explicit justification
- No API keys in client-side code for production; IAM or Cognito auth for production APIs
- S3 access levels (guest, authenticated, owner) set appropriately; verify bucket policies — **Warning** if overly permissive
- Separate sandbox and production environments; never deploy dev configurations to production

## General Requirements

- Secrets only in AWS Secrets Manager or Systems Manager Parameter Store — never inline in code or IaC
- Tag all resources: service, environment, owner, cost-center, data-classification (`data-classification: public|internal|confidential` on everything handling data)
- Document key management strategy incl. rotation in `design.md`
- Access logging for data operations: CloudTrail, S3 access logs, database audit logs
