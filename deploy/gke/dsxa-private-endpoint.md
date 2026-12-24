# DSXA private endpoint for the Windows test VM

Endpoint: `http://10.150.0.9:5000`. Project se-project-388112; cluster gs-cluster
in us-east4; service dsx-connect-bench/dsxa-private.

Reserved internal address dsxa-private in the default VPC's us-east4 default
subnet. Internal passthrough Network Load Balancer; TCP 5000; cross-region private
access enabled because win2022-agent-test is in us-central1-a. Source ranges are
restricted to that VM's internal IP, 10.128.0.17/32. No public forwarding endpoint
is created. The original ClusterIP service remains available for DSX-Connect.

From PowerShell on win2022-agent-test:

```powershell
Test-NetConnection 10.150.0.9 -Port 5000
Invoke-RestMethod -Method Post -Uri 'http://10.150.0.9:5000/scan/binary/v2' -ContentType 'application/octet-stream' -InFile 'C:\Temp\sample.pdf' -TimeoutSec 120 | ConvertTo-Json -Depth 20
```

The repository also contains scripts/windows/scan-dsxa-private.ps1. Direct DSXA
requests return scanner verdicts; they do not create DSX-Connect jobs or apply
Protection Profile remediation. Send requests while the scanner is running; the
weekday 8 PM/7 AM America/Chicago schedule also controls DSXA. The load balancer
and reserved address persist while application replicas are zero.

Apply/update the service with deploy/gke/dsxa-private-service.yaml. To permit a
different VM, review/update loadBalancerSourceRanges with its internal address.
If the Windows VM is deleted/recreated, verify its IP before changing access.
Load balancer costs may continue overnight even when the scanner is stopped.

## Validation — December 16, 2026

Private forwarding rule uses INTERNAL mode and global access, TCP 5000. Generated
firewall rule k8s-fw-ac8a27a1cb56a4f6cac85ed0c543aea0 has destination 10.150.0.9
and source 10.128.0.17/32. Backend health is HEALTHY. GCP Connectivity Test
`dsxa-private-from-win2022` reported REACHABLE, with 50/50 successful probes from
the Windows VM source. After cold-start capacity provisioning, a harmless 607-byte
PDF submitted through a temporary API port-forward returned Benign / PDFFileType,
scan GUID c5cb7368506640858d46155cd492e28d. This verifies network reachability and
scanner API separately; a file upload executed inside Windows was not performed.

DSXA was started early from the overnight pause for this request. Its saved
replica annotation was preserved, and the normal daily schedule remains active.
