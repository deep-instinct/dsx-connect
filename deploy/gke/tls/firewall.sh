#!/bin/sh
set -eu
# Run before applying public-services.yaml. Existing rules need not be recreated.
gcloud compute firewall-rules create dsx-tls-allow-office \
  --project se-project-388112 --network default --direction INGRESS --priority 800 \
  --allow tcp:443 --source-ranges 35.146.207.39/32 \
  --destination-ranges 136.23.74.73/32,35.199.53.28/32 \
  --description 'Allow approved office IP to DSX console and DSXA HTTPS endpoints'
gcloud compute firewall-rules create dsx-tls-deny-other-sources \
  --project se-project-388112 --network default --direction INGRESS --priority 900 \
  --action DENY --rules tcp:443 --source-ranges 0.0.0.0/0 \
  --destination-ranges 136.23.74.73/32,35.199.53.28/32 \
  --description 'Deny other HTTPS clients; port 80 separately serves ACME only'

# Windows VM may use scanner HTTPS, but is not allowed to use console HTTPS.
gcloud compute firewall-rules create dsxa-tls-allow-win2022 \
  --project se-project-388112 --network default --direction INGRESS --priority 800 \
  --allow tcp:443 --source-ranges 34.45.24.180/32 \
  --destination-ranges 35.199.53.28/32 \
  --description 'Allow win2022-agent-test public egress IP to DSXA HTTPS only'
