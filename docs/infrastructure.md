# Infrastructure: Kubernetes and AWS

How SnipVault would run in production: Kubernetes manifests (`infra/k8s/`, kustomize) on an
EKS cluster with managed Postgres and Redis, all created by Terraform (`infra/terraform/`).

**This is written and validated, never applied**: no AWS account is involved (see the
non-goals in [project_description.md](../project_description.md)). CI proves the config is
well-formed: kubeconform checks every rendered manifest against the Kubernetes API schemas,
and `terraform validate` type-checks the Terraform. The runtime behaviour was also checked
locally (below).

```
                 ┌──────────────────────────── VPC (3 AZs) ─────────────────────────────┐
client ──► NLB ──┼─► ingress-nginx ──► api pods (2–6, HPA) ──► RDS Postgres (multi-AZ)  │
                 │                         │                └─► ElastiCache Redis (TLS) │
                 │                         └─► Redis queue ──► worker pods ◄── beat (1)  │
                 │   Prometheus (monitoring ns) ──scrapes──► api :8000, worker :9101     │
                 └──────────────────────────────────────────────────────────────────────┘
   ECR (images)   Secrets Manager (snipvault/<env>/app) ──► Secret snipvault-secrets
```

## Kubernetes (`infra/k8s/`)

| File | What |
|---|---|
| `base/namespace.yaml` | Namespace `snipvault`, Pod Security Admission level `restricted` (enforced) |
| `base/api.yaml` | Deployment, Service, HPA (CPU 70%, 2–6 pods), PodDisruptionBudget |
| `base/worker.yaml` | Celery worker Deployment (`--pool=threads`), PodDisruptionBudget |
| `base/beat.yaml` | Celery Beat: one replica, `Recreate` strategy |
| `base/migrate-job.yaml` | `alembic upgrade head`, once per release |
| `base/ingress.yaml` | Public routes: `/v1`, `/docs`, `/openapi.json` only |
| `base/network-policies.yaml` | Deny all ingress, then allow ingress-nginx → API and Prometheus → metrics |
| `base/config.env` | Non-secret settings (a generated ConfigMap) |
| `overlays/production/` | ECR image, host name and TLS, connection budget |
| `deploy.sh` | Ordered deploy: migrate, then roll out |

### Choices worth knowing

- **Hardened pods.** Every container runs as UID 10001 with a read-only root filesystem
  (only an `emptyDir` at `/tmp` is writable), all Linux capabilities dropped, no privilege
  escalation, and the default seccomp profile. Pods get no Kubernetes API token. The
  namespace *enforces* the `restricted` Pod Security level, so a pod that loosens any of this
  is rejected at admission.
- **Migrations before code.** The migrate Job upgrades the schema; the API and worker have a
  `wait-for-migrations` init container (`alembic current` must report `(head)`), so new code
  never starts against an old schema. Old pods keep serving during a rollout, so migrations
  must stay backward compatible (add a column, deploy, then remove the old one later).
  A Job's pod template is immutable, so `deploy.sh` deletes the previous Job before applying.
- **Zero-downtime rollouts.** `maxUnavailable: 0`, readiness on `GET /v1/health`, and a 5 s
  `preStop` pause so the ingress controller stops routing to a pod before uvicorn starts its
  20 s graceful shutdown. The worker gets 60 s to finish running tasks; anything cut off is
  redelivered (`acks_late`) and safe to rerun (idempotent tasks).
- **Liveness only, on purpose.** Probes don't check Postgres: if the database blips, every
  pod failing its probe at once would turn a brief outage into a restart storm.
- **The proxy-header rule, again.** As in compose, uvicorn trusts `X-Forwarded-For` from any
  peer (`FORWARDED_ALLOW_IPS=*`), which is safe only because the NetworkPolicy lets nothing
  but ingress-nginx and Prometheus reach the API, and ingress-nginx overwrites the header.
- **Config changes roll pods.** The ConfigMap is generated with a content hash in its name,
  so changing a value changes every pod template that uses it.
- **No CPU limits.** CPU requests drive scheduling and the HPA; limits would only add
  throttling latency. Memory is limited (argon2 uses 64 MiB per login in flight).

### Connection budget

Each API pod can open up to `db_pool_size + db_max_overflow` Postgres connections; each worker
thread opens one (NullPool). Production sets the overflow to 5:

```
6 API pods × (5 + 5)  +  2 workers × 4 threads  =  68 connections   (+ the migrate Job)
```

RDS sets `max_connections` from instance memory: around 200 on the default `db.t4g.small`.
Raising the HPA's `maxReplicas` means checking this sum again (or adding PgBouncer).

### Secrets

No secret is in git. Terraform generates the database password, Redis auth token, and JWT
key, and stores the three required settings in Secrets Manager as `snipvault/<env>/app`.
Copy them into the cluster's Secret:

```bash
aws secretsmanager get-secret-value --secret-id snipvault/production/app \
    --query SecretString --output text \
  | jq -r 'to_entries[] | "\(.key)=\(.value)"' \
  | kubectl create secret generic snipvault-secrets -n snipvault --from-env-file=/dev/stdin \
      --dry-run=client -o yaml | kubectl apply -f -
```

A test (`tests/unit/test_deploy_config.py`) checks the secret's keys are exactly the settings
that have no default, and that every ConfigMap key is a real setting (pydantic-settings would
otherwise ignore a misspelled one silently).

### Cluster prerequisites

- **ingress-nginx**, exposed through an NLB with `externalTrafficPolicy: Local` (or proxy
  protocol), so it sees client addresses. Without that, every request appears to come from the
  load balancer and all clients share one rate-limit bucket.
- **metrics-server**, which the HPA reads CPU usage from.
- **Prometheus** in a namespace named `monitoring`, discovering pods by their
  `prometheus.io/*` annotations. Load `ops/prometheus/alerts.yml` and the Grafana dashboard.
- Optionally **cert-manager** to issue the `snipvault-tls` certificate.

### Deploying

```bash
docker build -t "$ECR_URL:1.0.0" . && docker push "$ECR_URL:1.0.0"   # tags are immutable
# set newName/newTag in overlays/production/kustomization.yaml, then:
infra/k8s/deploy.sh production
```

## AWS (`infra/terraform/`)

| File | Creates |
|---|---|
| `network.tf` | VPC across 3 AZs: public, private (nodes and pods), database, and cache subnets; a NAT gateway per AZ |
| `eks.tf` | EKS cluster and a managed node group (`terraform-aws-modules/eks`), with network policy enforcement on in the VPC CNI |
| `data-stores.tf` | RDS Postgres 16 and ElastiCache Redis 7, with their security groups and parameter groups |
| `app.tf` | ECR repository and the Secrets Manager secret |

- **Network isolation.** Postgres and Redis live in subnets with no internet route, and their
  security groups admit only the EKS nodes' security group, on their one port.
- **Encryption everywhere.** RDS storage is encrypted and `rds.force_ssl` is on (the app
  connects with `ssl=require`); Redis has at-rest and in-transit encryption with an auth token
  (`rediss://`, certificates verified); Kubernetes Secrets are envelope-encrypted with KMS.
- **Availability.** RDS multi-AZ with automatic failover; Redis primary plus replica in
  another AZ; nodes and API pods spread across zones.
- **Redis can't lose jobs to eviction.** `maxmemory-policy volatile-lru` evicts only keys with
  a TTL. Cache entries and job results have one; Celery's queues don't. Redis keeps no
  backups, since it holds only derived data.
- **Hard to destroy by accident.** RDS has deletion protection and a final snapshot; images
  are scanned on push and tags are immutable.
- **Least exposure.** The Kubernetes API endpoint accepts only the CIDRs you list (the
  variable has no default and rejects `0.0.0.0/0`). Pods can't use the node's IAM role
  (IMDSv2, hop limit 1).
- **State holds secrets.** Generated passwords are in the Terraform state, so state goes in an
  encrypted, versioned S3 bucket with restricted access (`backend.hcl.example`).

Validate locally, without AWS credentials:

```bash
cd infra/terraform
terraform fmt -check && terraform init -backend=false && terraform validate
```

At list prices this setup costs very roughly $250/month (EKS control plane, three NAT gateways,
two nodes, multi-AZ RDS, two Redis nodes). `single_nat_gateway = true` and `db_multi_az = false`
cut that for a trial environment, at the cost of availability.

## What was checked, and how

| Check | How |
|---|---|
| Manifests are valid Kubernetes objects | kustomize build + kubeconform (strict, Kubernetes 1.33 schemas), in CI |
| Terraform is well-formed and type-correct | `terraform fmt -check` and `terraform validate` with locked providers, in CI |
| Config matches the app | `tests/unit/test_deploy_config.py` (settings, secret keys, ports, versions) |
| The app runs under the pods' restrictions | the compose stack with a read-only root, only `/tmp` writable, all capabilities dropped, and no privilege escalation passed the full smoke test |
| `wait-for-migrations` works | in the real image: waits on an empty database, exits once `alembic upgrade head` finishes |
| TLS connection settings are honoured | asyncpg receives `ssl=require`; redis-py and Celery read `ssl_cert_reqs=required` |

## Next steps (not done)

- Sync the Secret with the External Secrets Operator instead of a one-off command.
- Push images from CI to ECR with GitHub OIDC (no long-lived AWS keys).
- Scale workers on queue length (KEDA) rather than a fixed count.
- A Redis-backed rate limiter, so limits don't scale with the number of API pods.
