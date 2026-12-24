# nip.io HTTPS for the lab

- https://dsx-connect.136.23.74.73.nip.io -> dsx-connect-api:8091
- https://dsxa.35.199.53.28.nip.io -> dsxa-scanner:5000

Two Caddy Deployments use the existing public IPs and manage individual trusted
Let's Encrypt certificates. Certificate/account state persists on separate 1Gi
PVCs. Image is pinned by digest. The proxies run without a Kubernetes API token,
with a non-root UID, and expose no administration endpoint. Health port 8080 is
used only by pod probes; public Services expose TCP 80 and 443 only.

HTTPS 443 is restricted to 35.146.207.39/32 at two layers:

1. GCP rule dsx-tls-allow-office permits this source at priority 800. Rule
   dsx-tls-deny-other-sources denies other 443 sources at priority 900. Both rules
   target only the two public VIPs; the GKE-generated allows have lower priority.
2. Caddy matches the actual remote IP and rejects other application clients.
   ExternalTrafficPolicy Local preserves the client IP; forwarded headers are not
   trusted for this decision.

Port 80 must be reachable publicly for HTTP-01 issuance/renewal. Caddy intercepts
active ACME challenge requests; every ordinary HTTP route returns 404. Automatic
HTTP-to-HTTPS redirects and TLS-ALPN challenges are disabled. GKE Services have
loadBalancerSourceRanges 0.0.0.0/0 intentionally to allow public ACME traffic;
HTTPS source restrictions depend on the explicit firewall rules plus proxy ACL.

Deployment order:

1. Create the two firewall rules (firewall.sh records the initial commands; they
   already exist in the live project).
2. Apply proxies.yaml; its ConfigMaps include the two Caddyfiles.
3. Apply ../public-services.yaml to route the existing VIPs to proxy 80/443.
4. Wait for backend health and successful production Let's Encrypt issuance.
5. Verify trusted HTTPS, application responses and ordinary HTTP 404.

Caddy retries failed challenges with backoff. Initial failures while GKE changes
forwarding rules do not require deleting state or repeatedly restarting the pods.
Certificates renew automatically while proxies run. Both Deployments are in
`dsx-connect-bench`, so the nightly schedule pauses them and restores their saved
replicas. Certificate state remains on disk; renewal resumes on startup. This also
means public ACME endpoints are unavailable while the namespace is paused.

The original raw public ports 8091/5000 are retired. Private Windows VM endpoints
10.150.0.9:8091 and 10.150.0.9:5000 remain direct HTTP and retain their existing
source restriction. Direct DSXA requests do not create DSX-Connect jobs.

To change the allowed public source, update the GCP allow rule and both Caddy
remote_ip matchers/ConfigMaps, then restart the proxies. Do not widen only the
Service source range and assume it controls HTTPS separately from port 80.

## Troubleshooting: "HTTPS suddenly stopped working"

Symptom observed 2026-12-18: `https://dsx-connect.136.23.74.73.nip.io/` timed
out at TCP level while `http://136.23.74.73/` still returned 200 and all pods,
Services, NEG endpoints, nodePorts, and health checks were healthy.

Cause: **not an outage — the source IP was not allowlisted.** Port 443 is
deliberately restricted to 35.146.207.39/32 (office) by
`dsx-tls-allow-office` (priority 800) / `dsx-tls-deny-other-sources` (priority
900). GCP firewall DENY drops packets, so a non-allowlisted client sees a TCP
**timeout**, never a RST, 403, or TLS error. The same rules cover the DSXA VIP
(35.199.53.28), which additionally allows the Windows VM egress IP
34.45.24.180/32.

Diagnosis checklist (in order):

1. `curl -v https://<host>/` — timeout on connect = firewall drop (expected for
   non-allowlisted IPs). Port 80 answering 200/404 confirms the LB and Caddy
   are alive.
2. `curl ifconfig.me` (or equivalent) from the client — compare against
   `gcloud compute firewall-rules describe dsx-tls-allow-office` source range.
   Office/VPN IP changes are the usual cause; home IPs and CGNAT will never
   match.
3. From inside the cluster, verify the data path is healthy:
   `kubectl port-forward svc/<proxy-svc> 8443:443` then
   `curl -k --resolve <host>:8443:127.0.0.1 https://<host>:8443/` — a 403 means
   Caddy's remote_ip ACL is working (traffic reached the proxy).
4. Only if steps 1–3 show the LB itself is wedged (e.g., 443 times out *from an
   allowlisted IP*): deleting and re-applying the `LoadBalancer` Service forces
   GKE to rebuild NEG/forwarding-rule plumbing. The static `loadBalancerIP`
   keeps the same VIP; both ports blip for ~1–2 minutes. On 2026-12-18 this was
   tried for the console service and reproduced identical (working) state —
   confirming the firewall, not the LB, was the cause.

Note: `deploy/gke/tls/*.yaml` manifests target namespace `dsx-connect-bench`,
but the live proxies and public Services currently run in `dsx-connect-demo`.
Re-apply manifests with the correct namespace or reconcile before reuse.

## Verified December 16, 2026

Both production certificates validate against a current public CA bundle. Console
issuer Let's Encrypt YE1; expires March 16, 2027. DSXA issuer Let's Encrypt YE2;
expires March 16, 2027. Console HTTPS returned 200 with Operator Console content.
A harmless PDF posted to scanner HTTPS returned 200 / Benign. Ordinary HTTP root,
API paths and nonexistent challenge paths returned 404 on both hosts. GCP
configuration analysis reported external ACME port 80 REACHABLE and non-allowlisted
HTTPS UNREACHABLE, denied by dsx-tls-deny-other-sources. A non-allowlisted pod source
with spoofed X-Forwarded-For received 403 from the proxy. Both certificate PVCs are
Bound. Initial challenge retries during load balancer reconfiguration resolved
without resetting certificate state.

## Windows VM scanner HTTPS access — December 16, 2026

DSXA also permits win2022-agent-test's public egress IP 34.45.24.180/32. Rule
`dsxa-tls-allow-win2022` allows TCP 443 only to 35.199.53.28, priority 800; the
scanner Caddy remote_ip matcher includes the same address. Console firewall and
proxy matchers remain office-only. If the VM's external IP changes, update this
rule and the scanner proxy configuration. Remote Windows session automation was
unavailable during setup; a TCP probe does not establish a completed file upload.
