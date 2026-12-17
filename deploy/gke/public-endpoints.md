# Bench console and scanner endpoints

Project se-project-388112; cluster gs-cluster, us-east4. Created December 16, 2026.

| Service | Private endpoint | Public endpoint |
| --- | --- | --- |
| DSX-Connect console/API | http://10.150.0.9:8091 | https://dsx-connect.136.23.74.73.nip.io |
| DSXA scanner | http://10.150.0.9:5000 | https://dsxa.35.199.53.28.nip.io |

Private access is restricted to win2022-agent-test (10.128.0.17/32). The internal
services share the reserved dsxa-private VIP on different ports, with cross-region
VPC access enabled. Original ClusterIP services are preserved.

Public access is restricted to the user-approved source 35.146.207.39/32. HTTPS uses trusted Let's Encrypt certificates on port 443. Explicit GCP firewall
rules and proxy remote-IP checks restrict application access. Public port 80 is
reserved for active ACME validation; ordinary HTTP routes return 404. No additional
console authentication was configured. See [TLS operations](tls/README.md).

Static regional PREMIUM addresses: dsx-console-public (136.23.74.73) and dsxa-public
(35.199.53.28). Public services use backend-service external passthrough load
balancers and Local external traffic policy. They now select the Caddy proxy pods
and expose ports 80/443; the raw public ports 8091/5000 are retired. Their addresses persist when application
replicas are paused. Load balancer costs can continue during the overnight pause.

Manifests:

- public-services.yaml
- dsx-connect-private-service.yaml
- dsxa-private-service.yaml

Apply with kubectl using context gke_se-project-388112_us-east4_gs-cluster. To update
the office/VPN source IP, update the dsx-tls-allow-office firewall rule and both proxy remote_ip matchers
following tls/README.md. Do not change only the Service source ranges, because
port 80 intentionally allows all certificate validators. The Windows VM may also use scanner HTTPS through its allowlisted public egress
IP 34.45.24.180; console HTTPS remains office-only. Private endpoints remain
available from that VM. The weekday 8 PM / 7 AM America/Chicago pause/resume
schedule still controls application availability, with weekends off.

A direct scanner request sends raw bytes to POST /scan/binary/v2, Content-Type
application/octet-stream. These requests return DSXA results without creating
DSX-Connect jobs or executing Protection Profiles.

## Validation — December 16, 2026

The current client source was verified as 35.146.207.39. The public console served
HTTP 200 with Operator Console content; public DSXA scanned a harmless 607-byte
PDF as Benign. GCP configuration analysis for the allowed office source reports
both public paths REACHABLE. Windows VM -> private console passed 50/50 live
connectivity probes; the private scanner path had already passed 50/50 probes.
Bench resume completed, with PostgreSQL and RabbitMQ ready before the remaining
workloads were restored. API deployment reached 1/1 ready.
