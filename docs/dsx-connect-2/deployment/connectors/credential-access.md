# Credential visibility and permissions

Authentication establishes the connector's repository identity. A secret, certificate, or workload identity does not define its access: provider IAM, resource grants, and account permissions do. Use a dedicated identity and grant the smallest resource boundary that supports the required operations.

## Check each operation separately

| Operation | Required visibility |
| --- | --- |
| Discover assets | List the sites, libraries, buckets, containers, projects, or directories that should appear in inventory. Account-wide listing can require broader permission than reading one known asset. |
| Enumerate files | List children/objects within each selected library, folder, bucket, or container. |
| Scan files | Read actual content, including any required decryption rights. Seeing an asset name does not prove content access. |
| Monitor changes | Read deltas, poll attachments, watch filesystem changes, or consume the configured event subscription. Event-infrastructure provisioning can require a separate administrative identity. |
| Remediate | Only the supported write, delete, copy, or tag actions requested by the protection profile, including access to a quarantine destination. |

A restricted credential can be appropriate. Supply known resource identifiers where the adapter supports them instead of granting account-wide discovery solely to populate inventory. Bootstrap identifiers do not bypass repository permissions. Provider access and the adapter's configured boundary both apply.

## Connector access boundaries

| Connector | Discovery and content access | Monitoring / remediation considerations |
| --- | --- | --- |
| [SharePoint](sharepoint.md) | Tenant search uses Graph `Sites.Read.All`. Restricted discovery uses `Sites.Selected`, an explicit site `read` grant, and configured site URLs/full Graph IDs. Enumerating libraries/folders and reading files remain separately verifiable operations. | Tenant mode polls drive deltas for enabled monitor scopes. Tenant remediation is disabled. |
| [OneDrive](../../../connectors/index.md) | Current adapter targets a configured user's drive; it does not enumerate every tenant user. Grant Graph access appropriate to that drive and verify listing and file reads. SharePoint site-search permissions alone are not a OneDrive user catalog. | Verify the specific adapter's monitoring and action support; do not infer it from shared Graph authentication. |
| [AWS S3](aws-s3.md) | `s3:ListAllMyBuckets` lists owned bucket names. A known bucket needs `s3:ListBucket` for enumeration and `s3:GetObject` for reads; encrypted objects can additionally need KMS decryption. Account bucket listing does not prove access to each bucket. | Configure event delivery separately. Grant `PutObjectTagging`, `DeleteObject`, or destination `PutObject` only for the actions used; moving also requires source read/delete. |
| [GCS](google-cloud-storage.md) | Object listing/reads require `storage.objects.list` and `storage.objects.get`, commonly through `roles/storage.objectViewer` on the target bucket. Bucket discovery additionally needs the configured bucket-list or Cloud Asset Inventory permissions at the relevant parent. | Pub/Sub consumption needs subscription access. Event setup/publishing and remediation create/delete/update rights are separate from object reads. |
| [Azure Blob](azure-blob-storage.md) | Container listing, blob listing, and blob reads are distinct. The current chart uses a connection string; account keys carry broad authority, while a restricted SAS may not list account containers. With token authentication, data access requires a data role such as Storage Blob Data Reader; a management Reader role is insufficient. | Grant write/delete/tag permissions only for supported actions. The chart does not automatically switch to managed identity because the SDK supports token credentials. |
| [Filesystem](filesystem.md) | Mount only the intended storage. The process UID/GID needs directory traversal/listing and file reads; cloud IAM cannot compensate for missing mount or OS access. | Watch support depends on the storage backend. Remediation needs OS write/delete rights and access to the destination. |
| [Jira](jira.md) | The token's scopes and its account's project, issue-security, and attachment permissions all apply. A token cannot reveal issues its account cannot see. | Polling uses the same visible issues. The adapter is read-only; Jira administration is not required for scanning. |

## Verify access before enabling protection

1. Check authentication and repository connectivity.
2. Discover the intended assets; verify restricted identities do not reveal resources outside their boundary.
3. Enumerate a small selected scope and scan an approved test file to prove content access.
4. If monitoring is enabled, modify an approved test file and verify a new job appears.
5. Test remediation separately on a disposable object only when that action is supported and required.

Discovery populates inventory; it does not enable protection. Protected scopes choose what DSX-Connect scans within the connector's access. They do not grant repository IAM rights or provide console user RBAC. Registration, healthy probes, and an asset appearing in inventory are not proof of complete coverage. Treat authorization errors and partial discovery as incomplete access, not as evidence that a repository is empty.

Provider references: [Graph site search](https://learn.microsoft.com/en-us/graph/api/site-search?view=graph-rest-1.0), [Graph Selected permissions](https://learn.microsoft.com/en-us/graph/permissions-selected-overview), [S3 bucket listing](https://docs.aws.amazon.com/AmazonS3/latest/userguide/list-buckets.html), [GCS IAM permissions](https://cloud.google.com/storage/docs/access-control/iam-permissions), and [Azure Blob data access](https://learn.microsoft.com/en-us/azure/storage/blobs/assign-azure-role-data-access).
