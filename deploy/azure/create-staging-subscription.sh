#!/bin/sh
set -eu
# Requires Event Grid subscription write access on this storage account.
az rest --subscription 74f35018-52da-4cae-abfa-473ed0a5b14d \
  --method put \
  --url '/subscriptions/74f35018-52da-4cae-abfa-473ed0a5b14d/resourceGroups/DeepInstinct-vnet-eus/providers/Microsoft.Storage/storageAccounts/dsxconnectsa/providers/Microsoft.EventGrid/eventSubscriptions/dsx-connect-lg-test-01-staging?api-version=2025-02-15' \
  --body @deploy/azure/eventgrid-lg-test-01-staging.json
